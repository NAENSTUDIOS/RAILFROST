from __future__ import annotations

from unittest.mock import patch

from scripts.request_judge_access import JUDGE_WORKSPACE_URL, main


def test_opens_judge_workspace_in_browser() -> None:
    with patch("scripts.request_judge_access.webbrowser.open", return_value=True) as open_browser:
        assert main() == 0

    open_browser.assert_called_once_with(JUDGE_WORKSPACE_URL, new=2)


def test_reports_when_browser_cannot_be_opened(capsys) -> None:
    with patch("scripts.request_judge_access.webbrowser.open", return_value=False):
        assert main() == 1

    captured = capsys.readouterr()
    assert JUDGE_WORKSPACE_URL in captured.err
    assert "does not issue Command Center access codes" in captured.out
