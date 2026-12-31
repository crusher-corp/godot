/**************************************************************************/
/*  editor_export_runner.h                                                */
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

#pragma once

#include "core/error/error_list.h"
#include "core/object/ref_counted.h"
#include "core/string/ustring.h"
#include "core/templates/vector.h"

class EditorData;
class EditorImportPlugin;
class ExportTemplateManager;

// Imports or exports a project from the command line without starting the editor interface.
// Only the file system scan, the importers and the exporters are set up. Projects which
// need more than that (see `can_run()`) are exported by `EditorNode` as usual.
class EditorExportRunner {
public:
	struct Request {
		bool import_only = false; // Nothing else is used in this case.
		String preset;
		String path;
		bool debug = false;
		bool pack_only = false;
		bool android_build_template = false;
		bool patch = false;
		Vector<String> patches;
	};

	enum Result {
		RESULT_SUCCESS,
		RESULT_FAILED,
		RESULT_NEEDS_EDITOR,
	};

private:
	static inline EditorData *editor_data = nullptr;
	static inline Vector<Ref<EditorImportPlugin>> extension_importers;

	static bool _is_tool_autoload(const String &p_path);
	static bool _has_export_script(const String &p_dir);
	static bool _is_addon_needed(const String &p_config_path);

public:
	// Quick checks made before anything is set up.
	static bool can_run(const Request &p_request);
	// Leaves everything ready for creating `EditorNode` if the result is `RESULT_NEEDS_EDITOR`.
	static Result run(const Request &p_request);
	static bool is_running() { return editor_data != nullptr; }
	static EditorData &get_editor_data();

	// Tells if an extension has editor plugins which can't be replaced here.
	static bool has_needed_extension_plugin();
	// Adds the import plugins of the loaded extensions, which their editor plugins do otherwise.
	static void add_extension_importers();

	// Makes the names of autoload singletons known to scripts, without creating the autoloads.
	static void init_autoload_names();

	// Runs the export itself and prints its errors. Needs `EditorExport` and a scanned `EditorFileSystem`.
	static Error export_preset(const Request &p_request, ExportTemplateManager *p_template_manager = nullptr);
};
