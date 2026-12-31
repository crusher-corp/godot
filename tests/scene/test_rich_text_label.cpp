/**************************************************************************/
/*  test_rich_text_label.cpp                                              */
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

#include "tests/test_macros.h"

TEST_FORCE_LINK(test_rich_text_label)

#ifndef ADVANCED_GUI_DISABLED

#include "scene/gui/rich_text_label.h"
#include "scene/main/scene_tree.h"
#include "scene/main/window.h"

namespace TestRichTextLabel {

TEST_CASE("[SceneTree][RichTextLabel] Custom minimum size with fit content") {
	// This is an anti-regression test case introduced in GH-116640. When the old minimum size behavior is removed, this test case should be removed too.
	RichTextLabel *test_label = memnew(RichTextLabel);
	Window *root = SceneTree::get_singleton()->get_root();
	root->add_child(test_label);

	real_t min_width = 50;

	test_label->set_fit_content(true);
	test_label->set_custom_minimum_size(Size2(min_width, 0));
	test_label->set_autowrap_mode(TextServer::AUTOWRAP_OFF);
	test_label->set_text("This is a long text that should be wrapped and exceeds minimum size.");
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			test_label->get_size().width > min_width,
			"Label width will increase to fit the text with AUTOWRAP_OFF.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_ARBITRARY);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			Math::is_equal_approx(test_label->get_size().width, min_width),
			"Label width will be equal to custom minimum width with AUTOWRAP_ARBITRARY.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			Math::is_equal_approx(test_label->get_size().width, min_width),
			"Label width will be equal to custom minimum width with AUTOWRAP_WORD.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			Math::is_equal_approx(test_label->get_size().width, min_width),
			"Label width will be equal to custom minimum width with AUTOWRAP_WORD_SMART.");

	memdelete(test_label);
}

TEST_CASE("[SceneTree][RichTextLabel] Removing many paragraphs at once") {
	Window *root = SceneTree::get_singleton()->get_root();
	RichTextLabel *labels[2];
	for (RichTextLabel *&label : labels) {
		label = memnew(RichTextLabel);
		label->set_size(Size2(200, 100));
		root->add_child(label);
		for (int i = 0; i < 12; i++) {
			label->push_bold();
			label->add_text(vformat("(%d) ", i));
			label->pop();
			label->add_text("line");
			label->add_newline();
		}
	}
	SceneTree::get_singleton()->process(0);

	const auto check_same = [&]() {
		SceneTree::get_singleton()->process(0);
		CHECK(labels[0]->get_parsed_text() == labels[1]->get_parsed_text());
		CHECK(labels[0]->get_paragraph_count() == labels[1]->get_paragraph_count());
		CHECK(labels[0]->get_total_character_count() == labels[1]->get_total_character_count());
		CHECK(labels[0]->get_content_height() == labels[1]->get_content_height());
		for (int i = 0; i < labels[0]->get_paragraph_count(); i++) {
			CHECK(labels[0]->get_paragraph_offset(i) == labels[1]->get_paragraph_offset(i));
		}
	};

	SUBCASE("From the start, as the editor log does") {
		CHECK(labels[0]->remove_paragraphs(0, 5, true));
		for (int i = 0; i < 5; i++) {
			CHECK(labels[1]->remove_paragraph(0, true));
		}
		check_same();
		CHECK(labels[0]->get_parsed_text().begins_with("(5) line\n(6) line"));
		for (RichTextLabel *label : labels) {
			label->add_text("added later");
			label->add_newline();
		}
		check_same();
	}

	SUBCASE("From the middle") {
		CHECK(labels[0]->remove_paragraphs(3, 4));
		for (int i = 0; i < 4; i++) {
			CHECK(labels[1]->remove_paragraph(3));
		}
		check_same();
	}

	SUBCASE("More than there are") {
		CHECK(labels[0]->remove_paragraphs(0, 1000));
		CHECK(labels[0]->get_parsed_text().is_empty());
		CHECK(labels[0]->get_paragraph_count() == 1);
		CHECK_FALSE(labels[0]->remove_paragraphs(1, 1));
		CHECK_FALSE(labels[0]->remove_paragraphs(0, 0));
	}

	for (RichTextLabel *label : labels) {
		memdelete(label);
	}
}

TEST_CASE("[SceneTree][RichTextLabel] Sizing with fit content") {
	RichTextLabel *test_label = memnew(RichTextLabel);
	Window *root = SceneTree::get_singleton()->get_root();
	root->add_child(test_label);

	real_t max_width = 50;
	real_t min_width = 25;

	test_label->set_fit_content(true);
	test_label->set_custom_maximum_size(Size2(max_width, 0));
	test_label->set_custom_minimum_size(Size2(min_width, 0));
	test_label->set_autowrap_mode(TextServer::AUTOWRAP_OFF);
	test_label->set_text("This is a long text that should be wrapped and exceeds minimum size.");
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			test_label->get_size().width <= max_width,
			"Label width will increase up to the custom maximum width with AUTOWRAP_OFF.");
	CHECK_MESSAGE(
			test_label->get_size().width > min_width,
			"Label width will increase beyond the custom minimum width with AUTOWRAP_OFF.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_ARBITRARY);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			test_label->get_size().width <= max_width,
			"Label width will increase up to the custom maximum width with AUTOWRAP_ARBITRARY.");
	CHECK_MESSAGE(
			test_label->get_size().width > min_width,
			"Label width will increase beyond the custom minimum width with AUTOWRAP_ARBITRARY.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			test_label->get_size().width <= max_width,
			"Label width will increase up to the custom maximum width with AUTOWRAP_WORD.");
	CHECK_MESSAGE(
			test_label->get_size().width > min_width,
			"Label width will increase beyond the custom minimum width with AUTOWRAP_WORD.");

	test_label->set_autowrap_mode(TextServer::AUTOWRAP_WORD_SMART);
	SceneTree::get_singleton()->process(0);

	CHECK_MESSAGE(
			test_label->get_size().width <= max_width,
			"Label width will increase up to the custom maximum width with AUTOWRAP_WORD_SMART.");
	CHECK_MESSAGE(
			test_label->get_size().width > min_width,
			"Label width will increase beyond the custom minimum width with AUTOWRAP_WORD_SMART.");

	memdelete(test_label);
}

TEST_CASE("[SceneTree][RichTextLabel] Font size wrapping paragraph does not add empty first line") {
	RichTextLabel *test_label = memnew(RichTextLabel);
	Window *root = SceneTree::get_singleton()->get_root();
	root->add_child(test_label);

	test_label->set_use_bbcode(true);

	test_label->set_text("[p][font_size=22]aaa[/font_size][/p]");
	SceneTree::get_singleton()->process(0);
	CHECK(test_label->get_paragraph_count() == 1);
	CHECK(test_label->get_character_line(0) == 0);

	test_label->set_text("[font_size=22][p]aaa[/p][/font_size]");
	SceneTree::get_singleton()->process(0);
	CHECK(test_label->get_paragraph_count() == 1);
	CHECK(test_label->get_character_line(0) == 0);

	memdelete(test_label);
}

} // namespace TestRichTextLabel

#endif // ADVANCED_GUI_DISABLED
