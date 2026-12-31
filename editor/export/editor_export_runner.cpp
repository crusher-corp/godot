/**************************************************************************/
/*  editor_export_runner.cpp                                              */
/**************************************************************************/
/*                         This file is part of:                          */
/*                             GODOT ENGINE                               */
/*                        https://godotengine.org                         */
/**************************************************************************/
/* Copyright (c) 2014-present Godot Engine contributors (see AUTHORS.md). */
/* Copyright (c) 2007-2014 Juan Linietsky, Ariel Manzur.                  */
/*                                                                        */
/* Permission is hereby granted, free of charge, to any person obtaining  */
/* a copy of this software and associated documentation files (the        */
/* "Software"), to deal in the Software without restriction, including    */
/* without limitation the rights to use, copy, modify, merge, publish,    */
/* distribute, sublicense, and/or sell copies of the Software, and to     */
/* permit persons to whom the Software is furnished to do so, subject to  */
/* the following conditions:                                              */
/*                                                                        */
/* The above copyright notice and this permission notice shall be         */
/* included in all copies or substantial portions of the Software.        */
/*                                                                        */
/* THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,        */
/* EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF     */
/* MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. */
/* IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY   */
/* CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,   */
/* TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE      */
/* SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.                 */
/**************************************************************************/

#include "editor_export_runner.h"

#include "core/config/engine.h"
#include "core/config/project_settings.h"
#include "core/extension/gdextension.h"
#include "core/io/config_file.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/io/resource_importer.h"
#include "core/io/resource_loader.h"
#include "core/io/resource_uid.h"
#include "core/object/class_db.h"
#include "core/object/script_language.h"
#include "editor/editor_data.h"
#include "editor/editor_node.h"
#include "editor/export/editor_export.h"
#include "editor/export/editor_export_platform.h"
#include "editor/export/editor_export_preset.h"
#include "editor/export/export_template_manager.h"
#include "editor/export/register_exporters.h"
#include "editor/file_system/editor_file_system.h"
#include "editor/file_system/editor_paths.h"
#include "editor/import/3d/resource_importer_scene.h"
#include "editor/import/editor_import_plugin.h"
#include "editor/settings/editor_settings.h"
#include "editor/translations/editor_translation_parser.h"

// Autoloads with tool scripts run in the editor, where they can change what gets exported.
bool EditorExportRunner::_is_tool_autoload(const String &p_path) {
	List<String> pending;
	HashSet<String> visited;
	pending.push_back(ResourceUID::ensure_path(p_path));

	while (!pending.is_empty()) {
		const String path = pending.front()->get();
		pending.pop_front();
		if (visited.has(path)) {
			continue;
		}
		visited.insert(path);

		const String ext = path.get_extension().to_lower();
		if (ext != "gd" && ext != "tscn") {
			return true; // Can't tell without loading it.
		}

		Error err = OK;
		const String text = FileAccess::get_file_as_string(path, &err);
		if (err != OK || text.contains("@tool")) {
			return true;
		}

		if (ext == "tscn") {
			List<String> dependencies;
			ResourceLoader::get_dependencies(path, &dependencies, true);
			for (const String &dependency : dependencies) {
				// Either "path::type" or "uid::type::fallback path".
				String dependency_path = ResourceUID::ensure_path(dependency.get_slice("::", 0));
				if (!FileAccess::exists(dependency_path) && dependency.get_slice_count("::") > 2) {
					dependency_path = dependency.get_slice("::", 2);
				}
				const String type = dependency.get_slice("::", 1);
				if (type == "Script" || type == "GDScript" || type == "PackedScene") {
					pending.push_back(dependency_path);
				}
			}
		}
	}

	return false;
}

// An extension says so with `affects_export`, otherwise the classes it registers tell.
bool EditorExportRunner::has_needed_extension_plugin() {
	for (const StringName &class_name : GDExtensionEditorPlugins::get_extension_classes()) {
		const ClassDB::ClassInfo *info = ClassDB::classes.getptr(class_name);
		if (!info || !info->gdextension || !info->gdextension->library) {
			return true;
		}
		Ref<ConfigFile> config;
		config.instantiate();
		if (config->load(info->gdextension->library->get_path()) != OK) {
			return true;
		}
		if (config->has_section_key("configuration", "affects_export")) {
			if (config->get_value("configuration", "affects_export")) {
				return true;
			}
			continue;
		}

		// Import plugins are added by `add_extension_importers()`.
		LocalVector<StringName> needed_classes;
		ClassDB::get_inheriters_from_class("EditorExportPlugin", needed_classes);
		ClassDB::get_inheriters_from_class("EditorSceneFormatImporter", needed_classes);
		ClassDB::get_inheriters_from_class("EditorScenePostImportPlugin", needed_classes);
		for (const StringName &needed_class : needed_classes) {
			const ClassDB::ClassInfo *needed_info = ClassDB::classes.getptr(needed_class);
			if (needed_info && needed_info->gdextension && needed_info->gdextension->library == info->gdextension->library) {
				return true;
			}
		}
	}
	return false;
}

void EditorExportRunner::add_extension_importers() {
	LocalVector<StringName> classes;
	ClassDB::get_inheriters_from_class("EditorImportPlugin", classes);
	for (const StringName &class_name : classes) {
		const ClassDB::ClassInfo *info = ClassDB::classes.getptr(class_name);
		if (!info || !info->gdextension || !ClassDB::can_instantiate(class_name)) {
			continue;
		}
		Ref<EditorImportPlugin> importer = Object::cast_to<EditorImportPlugin>(ClassDB::instantiate(class_name));
		if (importer.is_valid()) {
			ResourceFormatImporter::get_singleton()->add_importer(importer);
			extension_importers.push_back(importer);
		}
	}
}

// Tells if a folder has a script that can change an export, or one that can't be read.
bool EditorExportRunner::_has_export_script(const String &p_dir) {
	Ref<DirAccess> da = DirAccess::open(p_dir);
	if (da.is_null()) {
		return true;
	}
	for (const String &file : da->get_files()) {
		const String ext = file.get_extension().to_lower();
		if (ext == "cs" || ext == "gdc") {
			return true;
		}
		if (ext != "gd") {
			continue;
		}
		Error err = OK;
		const String text = FileAccess::get_file_as_string(p_dir.path_join(file), &err);
		if (err != OK) {
			return true;
		}
		// Settings and autoloads can be changed without being saved, and still end up in the exported project.
		static const char *const needed_words[] = { "EditorExportPlugin", "add_export_plugin", "EditorImportPlugin", "add_import_plugin", "add_scene_format_importer_plugin", "add_scene_post_import_plugin", "add_autoload_singleton", "set_setting" };
		for (const char *word : needed_words) {
			if (text.contains(word)) {
				return true;
			}
		}
	}
	for (const String &dir : da->get_directories()) {
		if (_has_export_script(p_dir.path_join(dir))) {
			return true;
		}
	}
	return false;
}

// An addon says so with `affects_export`, otherwise its scripts tell.
bool EditorExportRunner::_is_addon_needed(const String &p_config_path) {
	Ref<ConfigFile> config;
	config.instantiate();
	if (config->load(p_config_path) != OK) {
		return true;
	}
	if (config->has_section_key("plugin", "affects_export")) {
		return config->get_value("plugin", "affects_export");
	}

	const String dir = p_config_path.get_base_dir();
	const String script_path = dir.path_join(config->get_value("plugin", "script", ""));
	if (script_path.get_extension().to_lower() != "gd") {
		return true;
	}
	// Another base script could be anywhere.
	bool is_plain = false;
	for (const String &line : FileAccess::get_file_as_string(script_path).split("\n")) {
		is_plain = is_plain || line.get_slice("#", 0).strip_edges().ends_with("extends EditorPlugin");
	}
	return !is_plain || _has_export_script(dir);
}

bool EditorExportRunner::can_run(const Request &p_request) {
	if (p_request.android_build_template || Engine::get_singleton()->is_recovery_mode_hint()) {
		return false;
	}

	if (!p_request.import_only) {
		Ref<ConfigFile> presets;
		presets.instantiate();
		if (presets->load("res://export_presets.cfg") != OK) {
			return false;
		}
		bool platform_supported = true; // An unknown preset only needs its error message.
		for (int i = 0; presets->has_section("preset." + itos(i)); i++) {
			const String section = "preset." + itos(i);
			if (presets->get_value(section, "name", "") == p_request.preset) {
				// The exporters of the other platforms use parts of the editor interface.
				const String platform = presets->get_value(section, "platform", "");
				platform_supported = platform == "Linux" || platform == "Linux/X11" || platform == "Windows Desktop" || platform == "Web";
				break;
			}
		}
		if (!platform_supported) {
			return false;
		}
	}

	// The C# export plugin belongs to its editor plugin.
	for (int i = 0; i < ScriptServer::get_language_count(); i++) {
		if (ScriptServer::get_language(i)->get_name() == "C#") {
			return false;
		}
	}

	// Editor plugins can add export and import plugins, so the ones that do are needed.
	if (has_needed_extension_plugin()) {
		return false;
	}
	if (ProjectSettings::get_singleton()->has_setting("editor_plugins/enabled")) {
		const Vector<String> addons = GLOBAL_GET("editor_plugins/enabled");
		for (const String &addon : addons) {
			if (_is_addon_needed(addon)) {
				return false;
			}
		}
	}

	for (const KeyValue<StringName, ProjectSettings::AutoloadInfo> &E : ProjectSettings::get_singleton()->get_autoload_list()) {
		if (_is_tool_autoload(E.value.path)) {
			return false;
		}
	}

	return true;
}

EditorData &EditorExportRunner::get_editor_data() {
	CRASH_COND(!editor_data);
	return *editor_data;
}

void EditorExportRunner::init_autoload_names() {
	for (const KeyValue<StringName, ProjectSettings::AutoloadInfo> &E : ProjectSettings::get_singleton()->get_autoload_list()) {
		if (E.value.is_singleton) {
			for (int i = 0; i < ScriptServer::get_language_count(); i++) {
				ScriptServer::get_language(i)->add_named_global_constant(E.value.name, Variant());
			}
		}
	}
}

EditorExportRunner::Result EditorExportRunner::run(const Request &p_request) {
	ERR_FAIL_COND_V(editor_data || EditorNode::get_singleton(), RESULT_FAILED);

	EditorNode::init_resource_state();
	editor_data = memnew(EditorData);
	EditorNode::register_importers();
	EditorFileSystem *file_system = memnew(EditorFileSystem);

	// The scan and all imports happen right here, there is no interface to keep responsive.
	file_system->set_use_threads(false);
	file_system->scan();

	// Extensions loaded by the scan can bring editor plugins as well.
	Result result = RESULT_NEEDS_EDITOR;
	if (file_system->is_editor_required() || has_needed_extension_plugin()) {
		// Nothing was changed yet.
	} else if (p_request.import_only) {
		result = RESULT_SUCCESS;
	} else {
		// None of these nodes enter the scene tree, so do what they would do there.
		EditorExport *editor_export = memnew(EditorExport);
		EDITOR_DEF("_export_preset_advanced_mode", false); // Could be accessed in EditorExportPreset.
		register_exporters();
		EditorNode::register_export_plugins();
		editor_export->load_config();
		editor_export->update_export_presets();

		result = export_preset(p_request) == OK ? RESULT_SUCCESS : RESULT_FAILED;

		for (int i = 0; i < editor_export->get_export_platform_count(); i++) {
			editor_export->get_export_platform(i)->cleanup();
		}
		memdelete(editor_export);
	}

	memdelete(file_system);
	for (const Ref<EditorImportPlugin> &importer : extension_importers) {
		ResourceFormatImporter::get_singleton()->remove_importer(importer);
	}
	extension_importers.clear();
	memdelete(editor_data);
	editor_data = nullptr;

	if (result != RESULT_NEEDS_EDITOR) {
		EditorTranslationParser::get_singleton()->clean_parsers();
		ResourceImporterScene::clean_up_importer_plugins();
		EditorSettings::destroy();
	}
	return result;
}

Error EditorExportRunner::export_preset(const Request &p_request, ExportTemplateManager *p_template_manager) {
	String export_error;
	Error err = OK;

	Ref<EditorExportPreset> export_preset;
	for (int i = 0; i < EditorExport::get_singleton()->get_export_preset_count(); ++i) {
		export_preset = EditorExport::get_singleton()->get_export_preset(i);
		if (export_preset->get_name() == p_request.preset) {
			break;
		}
		export_preset.unref();
	}

	if (export_preset.is_null()) {
		Ref<DirAccess> da = DirAccess::create(DirAccess::ACCESS_RESOURCES);
		if (da->file_exists("res://export_presets.cfg")) {
			err = FAILED;
			export_error = vformat(
					"Invalid export preset name: %s.\nThe following presets were detected in this project's `export_presets.cfg`:\n\n",
					p_request.preset);
			for (int i = 0; i < EditorExport::get_singleton()->get_export_preset_count(); ++i) {
				// Write the preset name between double quotes since it needs to be written between quotes on the command line if it contains spaces.
				export_error += vformat("        \"%s\"\n", EditorExport::get_singleton()->get_export_preset(i)->get_name());
			}
		} else {
			err = FAILED;
			export_error = "This project doesn't have an `export_presets.cfg` file at its root.\nCreate an export preset from the \"Project > Export\" dialog and try again.";
		}
	} else {
		Ref<EditorExportPlatform> platform = export_preset->get_platform();
		const String export_path = p_request.path.is_empty() ? export_preset->get_export_path() : p_request.path;
		if (export_path.is_empty()) {
			err = FAILED;
			export_error = vformat("Export preset \"%s\" doesn't have a default export path, and none was specified.", p_request.preset);
		} else if (platform.is_null()) {
			err = FAILED;
			export_error = vformat("Export preset \"%s\" doesn't have a matching platform.", p_request.preset);
		} else {
			export_preset->update_value_overrides();
			if (p_request.pack_only) { // Only export .pck or .zip data pack.
				if (export_path.ends_with(".zip")) {
					if (p_request.patch) {
						err = platform->export_zip_patch(export_preset, p_request.debug, export_path, p_request.patches);
					} else {
						err = platform->export_zip(export_preset, p_request.debug, export_path);
					}
				} else if (export_path.ends_with(".pck")) {
					if (p_request.patch) {
						err = platform->export_pack_patch(export_preset, p_request.debug, export_path, p_request.patches);
					} else {
						err = platform->export_pack(export_preset, p_request.debug, export_path);
					}
				} else {
					ERR_PRINT(vformat("Export path \"%s\" doesn't end with a supported extension.", export_path));
					err = FAILED;
				}
			} else { // Normal project export.
				String config_error;
				bool missing_templates;
				if (p_request.android_build_template && p_template_manager) {
					p_template_manager->install_android_template(export_preset);
				}
				if (!platform->can_export(export_preset, config_error, missing_templates, p_request.debug)) {
					ERR_PRINT(vformat("Cannot export project with preset \"%s\" due to configuration errors:\n%s", p_request.preset, config_error));
					err = missing_templates ? ERR_FILE_NOT_FOUND : ERR_UNCONFIGURED;
				} else {
					platform->clear_messages();
					err = platform->export_project(export_preset, p_request.debug, export_path);
				}
			}
			if (err != OK) {
				export_error = vformat("Project export for preset \"%s\" failed.", p_request.preset);
			} else if (platform->get_worst_message_type() >= EditorExportPlatform::EXPORT_MESSAGE_WARNING) {
				export_error = vformat("Project export for preset \"%s\" completed with warnings.", p_request.preset);
			}
		}
	}

	if (err != OK) {
		ERR_PRINT(export_error);
	} else if (!export_error.is_empty()) {
		WARN_PRINT(export_error);
	}
	return err;
}
