"""Elixir lexing: `#` comments, with strings, heredocs, sigils, character literals and docs read as content."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from agent_comment_lint import engine
from agent_comment_lint.lexers import LexError, family_for
from support import LONG, comments, found

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(REPO, "tests", "fixtures", "phoenix")
WRAPPER = os.path.join(REPO, "hooks", "agent-comment-lint-hook.sh")
SHELL = shutil.which("sh") or shutil.which("bash")


def fixture(name):
    with open(os.path.join(FIXTURES, name + ".txt"), encoding="utf-8") as handle:
        return handle.read()


def comment_lines(path, text):
    """The 1-based numbers of the lines that hold a comment, as the lexer for `path` sees them."""
    return [number for number, parts in enumerate(comments(path, text), 1) if parts]


class TestScope(unittest.TestCase):
    def test_ex_and_exs_files_are_covered(self):
        for name in ("a.ex", "lib/a/b.ex", "mix.exs", "config/runtime.exs", "test/a_test.exs"):
            self.assertEqual(family_for(name).name, "elixir", name)

    def test_templates_are_not_covered(self):
        for name in ("a.heex", "a.eex", "a.leex", "a.ex.bak"):
            self.assertIsNone(family_for(name), name)


class TestComments(unittest.TestCase):
    def test_consecutive_hash_lines_are_one_block(self):
        self.assertEqual(found("a.ex", "# one\n# two\nx = 1\n"), [("C1", 1)])

    def test_an_indented_block_is_one_block(self):
        text = "defmodule A do\n  # one\n  # two\n  def f, do: 1\nend\n"
        self.assertEqual(found("a.ex", text), [("C1", 2)])

    def test_one_line_passes(self):
        self.assertEqual(found("a.exs", "# Seeds the demo data.\nx = 1\n"), [])

    def test_a_trailing_comment_is_reported(self):
        self.assertEqual(found("a.ex", "x = 1 # see ADR-9\n"), [("C3", 1)])

    def test_a_long_comment_line_is_reported(self):
        self.assertEqual(found("a.ex", "# %s\n" % LONG), [("C7", 1)])

    def test_windows_line_endings_lex_like_newlines(self):
        text = '# one\n# two\nx = "a\n# b"\ns = """\n# c\n"""\n# three\n# four\n'
        self.assertEqual(found("a.ex", text.replace("\n", "\r\n")), found("a.ex", text))
        self.assertEqual(found("a.ex", text), [("C1", 1), ("C1", 8)])


class TestInterpolation(unittest.TestCase):
    def test_interpolation_in_a_string_opens_no_comment(self):
        self.assertEqual(comments("a.ex", 'IO.puts("#{name} # see ADR-9")\n'), [[]])

    def test_a_nested_string_inside_interpolation_is_followed(self):
        text = 'x = "a #{"}" <> "#{b}" <> "#"} c" # see ADR-9\n'
        self.assertEqual(comments("a.ex", text), [["# see ADR-9"]])

    def test_braces_inside_interpolation_are_counted(self):
        self.assertEqual(comments("a.ex", 'x = "#{%{a: 1}[:a]} # b" # c\n'), [["# c"]])

    def test_interpolation_in_a_heredoc_is_content(self):
        self.assertEqual(found("a.ex", 's = """\n#{"\\"""" <> x}\n# see ADR-9\n"""\n'), [])

    def test_interpolation_in_a_charlist_is_content(self):
        self.assertEqual(comments("a.ex", "x = 'a#{\"'\"}# b' # c\n"), [["# c"]])

    def test_interpolation_in_a_lowercase_sigil_is_content(self):
        self.assertEqual(comments("a.ex", 'x = ~s(#{")"} # b) # c\n'), [["# c"]])
        self.assertEqual(comments("a.ex", 'x = ~r/#{"/"}#/ # c\n'), [["# c"]])

    def test_interpolation_may_span_lines(self):
        text = 'x = "#{\n  Enum.join(["}", "#"])\n} # b"\n# see ADR-9\n'
        self.assertEqual(found("a.ex", text), [("C3", 4)])

    def test_an_escaped_interpolation_is_plain_text(self):
        self.assertEqual(comments("a.ex", 'x = "\\#{" # c\n'), [["# c"]])


class TestStrings(unittest.TestCase):
    def test_a_hash_in_a_string_or_charlist_is_content(self):
        self.assertEqual(comments("a.ex", "x = {\"# a\", '# b'} # c\n"), [["# c"]])

    def test_an_escaped_quote_does_not_close_the_string(self):
        self.assertEqual(comments("a.ex", 'x = "a\\"# b" # c\n'), [["# c"]])
        self.assertEqual(comments("a.ex", "x = 'a\\'# b' # c\n"), [["# c"]])

    def test_a_string_may_span_lines(self):
        self.assertEqual(found("a.ex", 'x = "one\n# two\n# three\n"\n'), [])

    def test_heredoc_payload_is_content(self):
        self.assertEqual(found("a.ex", 'x = """\n# one\n# see ADR-9\n"""\n'), [])
        self.assertEqual(found("a.ex", "x = '''\n# one\n# see ADR-9\n'''\n"), [])

    def test_a_heredoc_closes_only_at_the_start_of_a_line(self):
        text = 'x = """\n  a """ b # c\n  # see ADR-9\n  """\n# see ADR-8\n'
        self.assertEqual(found("a.ex", text), [("C3", 5)])

    def test_a_comment_after_a_heredoc_close_is_read(self):
        self.assertEqual(found("a.ex", 'x = """\n  a\n  """ |> String.trim() # see ADR-9\n'), [("C3", 3)])

    def test_a_single_quote_inside_a_double_quoted_heredoc_is_content(self):
        self.assertEqual(found("a.ex", "x = \"\"\"\n  it's ''' and '\n  \"\"\"\n# one\n"), [])


class TestCharacterLiterals(unittest.TestCase):
    def test_a_question_mark_hash_is_a_character(self):
        self.assertEqual(comments("a.ex", "x = ?# # see ADR-9\n"), [["# see ADR-9"]])

    def test_quote_characters_open_no_string(self):
        self.assertEqual(comments("a.ex", "x = [?\", ?'] # c\n"), [["# c"]])

    def test_escaped_characters_are_one_literal(self):
        self.assertEqual(comments("a.ex", "x = [?\\\\, ?\\\", ?\\#, ?\\s] # c\n"), [["# c"]])

    def test_a_question_mark_ending_a_name_is_part_of_it(self):
        self.assertEqual(comments("a.ex", 'if valid?, do: "#" # c\n'), [["# c"]])
        self.assertEqual(comments("a.ex", "x = empty?(\"#\") # c\n"), [["# c"]])

    def test_a_name_ending_in_a_combining_mark_keeps_its_question_mark(self):
        self.assertEqual(found("a.ex", 's = "#{\u0939\u0948\u0902?}"\n'), [])
        self.assertEqual(found("a.ex", "\u0939\u0948\u0902?# see ADR-9\n"), [("C3", 1)])

    def test_a_question_mark_after_a_bang_name_starts_a_character(self):
        self.assertEqual(comments("a.ex", "x = foo!?\" # c\n"), [["# c"]])


class TestSigils(unittest.TestCase):
    def test_every_delimiter_holds_a_hash(self):
        for sigil in ("~s(a#b)", "~S[a#b]", "~r/#/", "~w<a #b>", "~s{a#b}", "~s|a#b|", '~s"a#b"', "~s'a#b'"):
            self.assertEqual(comments("a.ex", "x = %s # c\n" % sigil), [["# c"]], sigil)

    def test_a_sigil_closes_at_its_first_closer_without_nesting(self):
        self.assertEqual(comments("a.ex", "x = ~s(a(b) # c\n"), [["# c"]])

    def test_modifiers_after_a_sigil_are_code(self):
        self.assertEqual(comments("a.ex", "x = ~r/a#b/iu # c\n"), [["# c"]])

    def test_an_uppercase_sigil_has_no_interpolation(self):
        self.assertEqual(comments("a.ex", "x = ~S(#{) # c\n"), [["# c"]])
        self.assertEqual(comments("a.ex", 'x = ~S"#{"  # c\n'), [["# c"]])

    def test_a_backslash_still_hides_the_closer_of_an_uppercase_sigil(self):
        self.assertEqual(comments("a.ex", "x = ~S(a\\)# b) # c\n"), [["# c"]])

    def test_a_multi_letter_uppercase_sigil_is_a_sigil(self):
        self.assertEqual(comments("a.ex", 'x = ~HTML"a#b" # c\n'), [["# c"]])
        self.assertEqual(comments("a.ex", "x = ~SQL2(a#b) # c\n"), [["# c"]])

    def test_heredoc_sigils_are_content(self):
        for opener in ('~s"""', '~S"""', "~c'''", '~SQL"""'):
            closer = opener[-3:]
            text = "x = %s\n  # one\n  # see ADR-9\n  %s\n# see ADR-8\n" % (opener, closer)
            self.assertEqual(found("a.ex", text), [("C3", 5)], opener)

    def test_a_tilde_that_starts_no_sigil_is_code(self):
        self.assertEqual(comments("a.ex", "x = a ~> b # c\n"), [["# c"]])
        self.assertEqual(comments("a.ex", 'x = a =~ "#" # c\n'), [["# c"]])


class TestHeex(unittest.TestCase):
    def test_a_heex_block_is_content(self):
        text = ('def show(assigns) do\n  ~H"""\n  <%!-- see ADR-9 --%>\n  <p class="#{@x}">it\'s {@name}</p>\n'
                '  <a href="#top"># one</a>\n  <%= "# two" %>\n  """\nend\n')
        self.assertEqual(found("a.ex", text), [])
        self.assertEqual(comment_lines("a.ex", text), [])


class TestDocs(unittest.TestCase):
    def test_doc_heredocs_are_not_comments(self):
        text = ('defmodule A do\n  @moduledoc """\n  # A\n\n  Does x.\n  Also y, see ADR-9.\n\n  ## Examples\n\n'
                '      iex> A.f()\n      1\n  """\n\n  @typedoc """\n  ## Fields\n  The %s\n  """\n'
                '  @type t :: map()\n\n  @doc ~S"""\n  ## Examples\n  #{not_interpolated}\n  """\n  def f, do: 1\nend\n'
                % LONG)
        self.assertEqual(found("a.ex", text), [])
        self.assertEqual(comment_lines("a.ex", text), [])

    def test_a_one_line_doc_is_content(self):
        self.assertEqual(found("a.ex", '@doc "# see ADR-9"\ndef f, do: 1\n'), [])


class TestAtoms(unittest.TestCase):
    def test_quoted_atoms_and_keys_are_content(self):
        self.assertEqual(comments("a.ex", 'x = {:"a#b", :\'c#d\'} # c\n'), [["# c"]])
        self.assertEqual(comments("a.ex", 'x = ["a#b": 1, "c#{d}#": 2] # c\n'), [["# c"]])

    def test_a_quoted_remote_call_is_content(self):
        self.assertEqual(comments("a.ex", 'Kernel."a#b"() # c\n'), [["# c"]])


class TestShebang(unittest.TestCase):
    def test_a_shebang_is_not_prose(self):
        self.assertEqual(found("a.exs", "#!/usr/bin/env elixir\n# Prints the seeds.\nIO.puts(1)\n"), [])

    def test_a_shebang_is_not_read_for_references_or_length(self):
        self.assertEqual(found("a.exs", "#!/usr/bin/env elixir docs/ADR-9 %s\n" % LONG), [])

    def test_a_shebang_after_the_first_line_is_a_comment(self):
        self.assertEqual(found("a.exs", "x = 1\n#!/usr/bin/env elixir\n# one\n"), [("C1", 2)])


class TestDirectives(unittest.TestCase):
    def test_tool_directives_are_not_prose(self):
        for directive in ("# credo:disable-for-next-line", "# credo:disable-for-this-file",
                          "# credo:disable-for-previous-line Credo.Check.Readability.MaxLineLength",
                          "# credo:disable-for-lines:3 Credo.Check.Refactor.Nesting",
                          "# coveralls-ignore-start", "# coveralls-ignore-stop", "# coveralls-ignore-next-line",
                          '# sobelow_skip ["Traversal.FileModule"]', "#credo:disable-for-next-line"):
            text = "# The API returns raw maps.\n%s\n# Kept as maps for speed.\nx = 1\n" % directive
            self.assertEqual(found("a.ex", text), [], directive)

    def test_two_directives_in_a_row_are_not_prose(self):
        self.assertEqual(found("a.ex", "  # coveralls-ignore-start\n  # credo:disable-for-next-line\n"), [])

    def test_a_directive_is_still_read_for_references_and_length(self):
        self.assertEqual(found("a.ex", "# credo:disable-for-next-line see ADR-9\n"), [("C3", 1)])
        self.assertEqual(found("a.ex", "# coveralls-ignore-start %s\n" % LONG), [("C7", 1)])

    def test_comments_that_only_look_like_directives_are_prose(self):
        for text in ("# credo: disable-for-next-line\n# two\n", "# credo:disable-for-nextline\n# two\n",
                     "# coveralls-ignore-startx\n# two\n", "# sobelow_skipped\n# two\n",
                     "# Credo:disable-for-this-file\n# two\n"):
            self.assertEqual(found("a.ex", text), [("C1", 1)], text)

    def test_a_directive_inside_a_heredoc_is_content(self):
        self.assertEqual(found("a.ex", 'x = """\n# credo:disable-for-this-file\n# see ADR-9\n"""\n'), [])


class TestUnterminated(unittest.TestCase):
    def assert_refused_at(self, text, line):
        with self.assertRaises(LexError) as caught:
            engine.check_text("a.ex", text)
        self.assertEqual(caught.exception.line, line, caught.exception.message)

    def test_a_string_charlist_or_sigil_that_never_closes_cannot_be_lexed(self):
        for opener in ('"never', "'never", "~s(never", "~S|never", '~r/never'):
            self.assert_refused_at("x = 1\ny = %s\n# one\n" % opener, 2)

    def test_a_heredoc_that_never_closes_cannot_be_lexed(self):
        self.assert_refused_at('x = 1\ny = """\n  never\n  ""\n', 2)
        self.assert_refused_at("x = 1\ny = ~S'''\n  never\n", 2)

    def test_an_interpolation_that_never_closes_cannot_be_lexed(self):
        self.assert_refused_at('x = 1\ny = "#{a"\n', 2)
        self.assert_refused_at("x = 1\ny = ~s(#{a)\n", 2)

    def test_interpolation_nested_past_the_stack_cannot_be_lexed(self):
        depth = 2000
        self.assert_refused_at("x = 1\ny = %sa%s\n" % ('"#{' * depth, '}"' * depth), 2)

    def test_text_after_a_heredoc_opener_cannot_be_lexed(self):
        self.assert_refused_at('x = """abc\n"""\n', 1)


class TestPhoenix(unittest.TestCase):
    """Files from a freshly generated Phoenix 1.8 app: the comment lines are those Elixir's own parser reports."""

    def test_core_components_reads_only_its_real_comments(self):
        text = fixture("core_components.ex")
        self.assertEqual(comment_lines("core_components.ex", text), [282, 305, 455] + list(range(482, 492)))
        self.assertEqual(found("core_components.ex", text), [("C1", 482)])

    def test_mix_exs_reads_only_its_real_comments(self):
        text = fixture("mix.exs")
        self.assertEqual(comment_lines("mix.exs", text), [18, 19, 20, 34, 38, 39, 40, 79, 80, 81, 82, 83, 84])
        self.assertEqual(found("mix.exs", text), [("C1", 18), ("C1", 38), ("C1", 79)])

    def test_runtime_exs_reads_only_its_real_comments(self):
        text = fixture("runtime.exs")
        expected = ([3, 4, 5, 6, 7, 8] + list(range(10, 19)) + [26, 31, 33, 35, 53, 56, 57, 60, 61, 62, 63, 64]
                    + [79, 80, 81, 82] + list(range(87, 118)) + list(range(119, 136)))
        self.assertEqual(comment_lines("runtime.exs", text), expected)
        self.assertEqual(found("runtime.exs", text),
                         [("C1", 3), ("C1", 10), ("C1", 56), ("C1", 60), ("C1", 79), ("C1", 87), ("C1", 119)])


def event(path, content):
    return json.dumps({"tool_name": "Write", "tool_input": {"file_path": path, "content": content}})


@unittest.skipUnless(SHELL, "no POSIX shell on PATH")
class TestClaudeCodeHook(unittest.TestCase):
    """The plugin's hook wrapper, as Claude Code runs it, on a Write to a `.ex` file."""

    def run_hook(self, content):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=os.path.realpath(tmp), AGENT_COMMENT_LINT_PYTHON=sys.executable)
            return subprocess.run([SHELL, WRAPPER], input=event("lib/greeter.ex", content).encode("utf-8"),
                                  capture_output=True, env=env)

    def test_a_bloated_comment_is_blocked(self):
        content = ("defmodule Greeter do\n  # Greets a user by name.\n  # The name comes from the session,\n"
                   "  # so it is always present here.\n  def hello(name), do: \"Hello, #{name}\"\nend\n")
        done = self.run_hook(content)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn(b"lib/greeter.ex:2: C1: 3-line prose block (limit 1)", done.stderr)

    def test_a_doc_heredoc_and_an_interpolated_string_are_allowed(self):
        content = ('defmodule Greeter do\n  @doc """\n  Greets a user.\n\n  ## Examples\n\n'
                   '      iex> Greeter.hello("Ann")\n      "Hello, Ann"\n  """\n'
                   '  def hello(name), do: "Hello, #{name}"\nend\n')
        done = self.run_hook(content)
        self.assertEqual((done.returncode, done.stderr), (0, b""))


if __name__ == "__main__":
    unittest.main()
