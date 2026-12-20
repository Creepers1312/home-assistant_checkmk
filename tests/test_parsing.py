"""Tests for the pure parsing helpers."""

from __future__ import annotations

import pytest

from custom_components.checkmk.parsing import (
    extract_macs,
    format_preview,
    is_problem,
    NameFilter,
    invalid_patterns,
    matches_filter,
    parse_pattern_list,
    PerfValue,
    parse_perf_data,
    parse_perf_data_full,
)


class TestParsePerfData:
    def test_empty_input_returns_empty_dict(self) -> None:
        assert parse_perf_data("") == {}
        assert parse_perf_data(None) == {}
        assert parse_perf_data([]) == {}

    def test_unsupported_input_type_returns_empty_dict(self) -> None:
        assert parse_perf_data(42) == {}
        assert parse_perf_data({"already": "parsed"}) == {}

    def test_single_metric_without_unit(self) -> None:
        assert parse_perf_data("load1=0.05") == {"load1": (0.05, None)}

    def test_single_metric_with_percent_unit(self) -> None:
        assert parse_perf_data("usage=90%") == {"usage": (90.0, "%")}

    def test_strips_thresholds(self) -> None:
        # Checkmk perf_data tokens often include ``;warn;crit;min;max``.
        result = parse_perf_data("rta=0.123ms;200;500;0")
        assert result == {"rta": (0.123, "ms")}

    def test_multiple_tokens_space_separated(self) -> None:
        result = parse_perf_data("load1=0.1 load5=0.2 load15=0.3")
        assert result == {
            "load1": (0.1, None),
            "load5": (0.2, None),
            "load15": (0.3, None),
        }

    def test_list_input_is_supported(self) -> None:
        result = parse_perf_data(["temp=21.5C", "humidity=55%"])
        assert result == {
            "temp": (21.5, "C"),
            "humidity": (55.0, "%"),
        }

    def test_negative_values(self) -> None:
        assert parse_perf_data("delta=-1.5") == {"delta": (-1.5, None)}

    def test_skips_unparsable_tokens(self) -> None:
        # ``=`` only, empty name, and missing value should all be skipped, while
        # a valid sibling token still ends up in the result.
        result = parse_perf_data("broken =alsobroken ok=1.0")
        assert result == {"ok": (1.0, None)}

    def test_returns_last_value_when_name_repeats(self) -> None:
        # Checkmk shouldn't normally do this, but we should at least not crash.
        result = parse_perf_data("x=1 x=2")
        assert result == {"x": (2.0, None)}


class TestParsePerfDataFull:
    def test_all_limits(self) -> None:
        result = parse_perf_data_full("fs_used=500;800;900;0;1000")
        assert result["fs_used"] == PerfValue(500.0, None, 800.0, 900.0, 0.0, 1000.0)

    def test_missing_and_empty_limits_are_none(self) -> None:
        perf = parse_perf_data_full("util=12.5%;;90")["util"]
        assert perf.unit == "%"
        assert perf.warn is None
        assert perf.crit == 90.0
        assert perf.min is None
        assert perf.max is None
        assert perf.limits() == {"crit": 90.0}

    def test_no_limits(self) -> None:
        assert parse_perf_data_full("load1=0.5")["load1"].limits() == {}

    def test_ranges_are_ignored(self) -> None:
        perf = parse_perf_data_full("x=1;10:20;@5:9;0;~:3")["x"]
        assert perf.limits() == {"min": 0.0}

    def test_limits_with_unit_suffix(self) -> None:
        perf = parse_perf_data_full("rta=0.1ms;200ms;500ms;0")["rta"]
        assert perf.limits() == {"warn": 200.0, "crit": 500.0, "min": 0.0}

    def test_negative_and_float_limits(self) -> None:
        perf = parse_perf_data_full("offset=-0.2;-1.5;2.5")["offset"]
        assert perf.limits() == {"warn": -1.5, "crit": 2.5}


class TestIsProblem:
    def test_ok_state_is_not_problem(self) -> None:
        assert is_problem({"state": 0}) is False

    def test_missing_state_treated_as_ok(self) -> None:
        assert is_problem({}) is False

    def test_warning_with_no_handling_is_problem(self) -> None:
        assert is_problem({"state": 1}) is True

    def test_critical_with_ack_is_not_problem(self) -> None:
        assert is_problem({"state": 2, "acknowledged": 1}) is False

    def test_critical_in_downtime_is_not_problem(self) -> None:
        assert is_problem({"state": 2, "scheduled_downtime_depth": 1}) is False

    @pytest.mark.parametrize("state", [1, 2, 3])
    def test_all_non_ok_states_are_problems(self, state: int) -> None:
        assert is_problem({"state": state}) is True


class TestParsePatternList:
    def test_empty_or_none_returns_empty_list(self) -> None:
        assert parse_pattern_list("") == []
        assert parse_pattern_list(None) == []
        assert parse_pattern_list([]) == []

    def test_splits_lines_and_strips(self) -> None:
        text = "  web-*\n\n  db-*  \nlb-?\n"
        assert parse_pattern_list(text) == ["web-*", "db-*", "lb-?"]

    def test_accepts_list_input(self) -> None:
        assert parse_pattern_list([" web ", "", "db"]) == ["web", "db"]


class TestMatchesFilter:
    def test_no_filters_matches_everything(self) -> None:
        assert matches_filter("anything", [], []) is True

    def test_include_only_drops_non_matches(self) -> None:
        assert matches_filter("web-01", ["web-*"], []) is True
        assert matches_filter("db-01", ["web-*"], []) is False

    def test_exclude_drops_match(self) -> None:
        assert matches_filter("ntp", [], ["ntp"]) is False
        assert matches_filter("cpu", [], ["ntp"]) is True

    def test_exclude_wins_over_include(self) -> None:
        # An include of ``*`` should still let the exclude drop the entry.
        assert matches_filter("ntp", ["*"], ["ntp"]) is False

    def test_glob_chars_supported(self) -> None:
        assert matches_filter("eth0", ["eth?"], []) is True
        assert matches_filter("vlan0", ["[ev]th?"], []) is False
        assert matches_filter("Filesystem /var", ["Filesystem *"], []) is True

    def test_match_is_case_sensitive(self) -> None:
        # Checkmk host/service names are case-sensitive; the filter mirrors that.
        assert matches_filter("WEB-01", ["web-*"], []) is False


    def test_regex_prefix(self) -> None:
        assert matches_filter("web-01", ["re:^web-\\d+$"], []) is True
        assert matches_filter("web-xx", ["re:^web-\\d+$"], []) is False

    def test_regex_is_unanchored_search(self) -> None:
        # ``re:`` behaves like ``re.search``: anchors are up to the user.
        assert matches_filter("prod-web-01", ["re:web"], []) is True
        assert matches_filter("prod-web-01", ["re:^web"], []) is False

    def test_glob_must_match_whole_name(self) -> None:
        assert matches_filter("xweb-01", ["web-*"], []) is False
        assert matches_filter("web", ["we"], []) is False

    def test_glob_and_regex_can_be_mixed(self) -> None:
        includes = ["db-*", "re:^web-0[12]$"]
        assert matches_filter("db-9", includes, []) is True
        assert matches_filter("web-02", includes, []) is True
        assert matches_filter("web-03", includes, []) is False

    def test_regex_exclude_wins_over_glob_include(self) -> None:
        assert matches_filter("web-test", ["web-*"], ["re:test$"]) is False
        assert matches_filter("web-prod", ["web-*"], ["re:test$"]) is True

    def test_ignore_case_applies_to_glob_and_regex(self) -> None:
        assert matches_filter("WEB-01", ["web-*"], [], ignore_case=True)
        assert matches_filter("WEB-01", ["re:^web"], [], ignore_case=True)
        assert not matches_filter("WEB-01", ["re:^web"], [])
        assert not matches_filter(
            "NTP Time", [], ["ntp*"], ignore_case=True
        )

    def test_literal_re_glob_after_migration(self) -> None:
        # ``[r]e:`` is how the 1.2 migration preserves a legacy ``re:`` glob.
        assert matches_filter("re:x", ["[r]e:*"], []) is True

    def test_metric_name_examples(self) -> None:
        metric_filter = NameFilter.from_patterns(
            ["fs_used*", "re:^if_.*_out$"], ["fs_used_percent"]
        )
        assert metric_filter.matches("fs_used")
        assert metric_filter.matches("if_eth0_out")
        assert not metric_filter.matches("if_eth0_in")
        assert not metric_filter.matches("fs_used_percent")

    def test_empty_name_filter_matches_everything(self) -> None:
        assert NameFilter().matches("anything")


class TestInvalidPatterns:
    def test_globs_are_never_invalid(self) -> None:
        assert invalid_patterns(["[", "*(", "web-*"]) == []

    def test_broken_regex_is_reported(self) -> None:
        assert invalid_patterns(["re:(", "re:ok", "re:[a-"]) == [
            "re:(",
            "re:[a-",
        ]


class TestExtractMacs:
    def test_lnx_if_plugin_output(self) -> None:
        # The exact format reported by the Linux interface check.
        service = {
            "plugin_output": (
                "[ens34], (up), MAC: 00:0C:29:6D:C5:A9, Speed: 10 GBit/s, "
                "In: 144 B/s (<0.01%), Out: 515 B/s (<0.01%)"
            )
        }
        assert extract_macs([service]) == {"00:0c:29:6d:c5:a9"}

    def test_winperf_if_hyphen_format_is_normalised(self) -> None:
        # Windows interface checks historically use hyphen separators; the
        # helper must normalise these to the colon form HA expects.
        service = {"plugin_output": "[Ethernet 2] MAC: 00-0C-29-6D-C5-A9, up"}
        assert extract_macs([service]) == {"00:0c:29:6d:c5:a9"}

    def test_multiple_interfaces_collect_all_macs(self) -> None:
        services = [
            {"plugin_output": "[eth0], (up), MAC: aa:bb:cc:dd:ee:01"},
            {"plugin_output": "[eth1], (up), MAC: aa:bb:cc:dd:ee:02"},
        ]
        assert extract_macs(services) == {
            "aa:bb:cc:dd:ee:01",
            "aa:bb:cc:dd:ee:02",
        }

    def test_duplicate_macs_are_deduplicated(self) -> None:
        services = [
            {"plugin_output": "MAC: aa:bb:cc:dd:ee:01"},
            {"plugin_output": "MAC: AA:BB:CC:DD:EE:01"},
        ]
        assert extract_macs(services) == {"aa:bb:cc:dd:ee:01"}

    def test_placeholder_mac_is_dropped(self) -> None:
        # 00:00:00:00:00:00 would falsely link every host that reports it.
        service = {"plugin_output": "MAC: 00:00:00:00:00:00"}
        assert extract_macs([service]) == set()

    def test_services_without_mac_are_ignored(self) -> None:
        services = [
            {"plugin_output": "Total CPU: 5.10%"},
            {"plugin_output": "Used: 6.83% - 398 GiB of 5.69 TiB"},
            {"plugin_output": None},
            {},
        ]
        assert extract_macs(services) == set()

    def test_empty_input(self) -> None:
        assert extract_macs([]) == set()

    def test_non_dict_entries_are_skipped(self) -> None:
        # Defensive: the coordinator should always hand us dicts, but the
        # helper must not crash if anything else slips through.
        assert extract_macs([None, "not a dict", 42]) == set()


class TestFormatPreview:
    def test_empty(self) -> None:
        assert format_preview([], "… and {n} more") == "-"

    def test_sorted_code_spans(self) -> None:
        assert format_preview(["b_x", "a*"], "x") == "- `a*`\n- `b_x`"

    def test_truncates_with_more_line(self) -> None:
        names = [f"h{i:02d}" for i in range(23)]
        lines = format_preview(names, "… und {n} weitere").splitlines()
        assert len(lines) == 21
        assert lines[19] == "- `h19`"
        assert lines[20] == "- … und 3 weitere"

    def test_exactly_limit_has_no_more_line(self) -> None:
        lines = format_preview([str(i) for i in range(20)], "{n}").splitlines()
        assert len(lines) == 20
