import polars as pl
import pytest

from fireflyer import filters as filters_mod


def test_normalize_accepts_well_formed_filter():
    out = filters_mod.normalize([
        {"column": "status", "op": "in", "values": ["paid", "pending"]}
    ])
    assert len(out) == 1
    assert out[0].column == "status"
    assert out[0].op == "in"
    assert out[0].values == ("paid", "pending")


def test_normalize_rejects_unknown_op():
    with pytest.raises(filters_mod.FilterError, match="op must be one of"):
        filters_mod.normalize([{"column": "x", "op": "eq", "values": [1]}])


def test_normalize_rejects_empty_values():
    with pytest.raises(filters_mod.FilterError, match="values must be a non-empty list"):
        filters_mod.normalize([{"column": "x", "op": "in", "values": []}])


def test_normalize_passes_through_filter_objects():
    f = filters_mod.Filter(column="x", op="ni", values=("a",))
    out = filters_mod.normalize([f])
    assert out == [f]


def test_apply_in_filters_rows():
    df = pl.DataFrame({"status": ["paid", "pending", "cancelled", "paid"]})
    fs = filters_mod.normalize(
        [{"column": "status", "op": "in", "values": ["paid"]}]
    )
    out = filters_mod.apply(df, fs)
    assert out["status"].to_list() == ["paid", "paid"]


def test_apply_ni_filters_rows():
    df = pl.DataFrame({"status": ["paid", "pending", "cancelled"]})
    fs = filters_mod.normalize(
        [{"column": "status", "op": "ni", "values": ["cancelled"]}]
    )
    out = filters_mod.apply(df, fs)
    assert out["status"].to_list() == ["paid", "pending"]


def test_apply_skips_unknown_column():
    """Required for crossfilters that don't apply to every chart's dataset."""
    df = pl.DataFrame({"status": ["paid", "pending"]})
    fs = filters_mod.normalize(
        [{"column": "country", "op": "in", "values": ["US"]}]
    )
    assert filters_mod.apply(df, fs).height == 2


def test_apply_stringifies_for_numeric_columns():
    df = pl.DataFrame({"id": [1, 2, 3]})
    fs = filters_mod.normalize(
        [{"column": "id", "op": "in", "values": ["1", "3"]}]
    )
    out = filters_mod.apply(df, fs)
    assert out["id"].to_list() == [1, 3]


def test_decode_tokens_groups_by_column():
    tokens = ["pie_a|status=paid", "pie_a|status=pending", "pie_b|region=eu"]
    decoded = filters_mod.decode_tokens(tokens)
    by_col = {f.column: f for f in decoded}
    assert by_col["status"].values == ("paid", "pending")
    assert by_col["region"].values == ("eu",)
    assert all(f.op == "in" for f in decoded)


def test_decode_tokens_excludes_emitter():
    """The source chart's own tokens drop out — it sees its full dataset."""
    tokens = ["pie_a|status=paid", "pie_b|region=eu"]
    decoded = filters_mod.decode_tokens(tokens, exclude_emitter="pie_a")
    assert [f.column for f in decoded] == ["region"]


def test_emitted_by_groups_only_emitter_tokens():
    tokens = [
        "pie_a|status=paid",
        "pie_a|status=pending",
        "pie_b|region=eu",
    ]
    a = filters_mod.emitted_by(tokens, "pie_a")
    assert len(a) == 1
    assert a[0].column == "status"
    assert a[0].values == ("paid", "pending")
    assert filters_mod.emitted_by(tokens, "pie_b") == [
        filters_mod.Filter(column="region", op="in", values=("eu",))
    ]
    assert filters_mod.emitted_by(tokens, "ghost") == []


def test_active_values_for_picks_emitter_and_column():
    tokens = [
        "pie_a|status=paid",
        "pie_a|status=pending",
        "pie_b|status=paid",   # different emitter — ignored
        "pie_a|region=eu",     # different column — ignored
    ]
    assert filters_mod.active_values_for(tokens, "pie_a", "status") == {
        "paid",
        "pending",
    }
    assert filters_mod.active_values_for(tokens, "pie_a", "region") == {"eu"}
    assert filters_mod.active_values_for(tokens, "pie_b", "status") == {"paid"}


def test_toggle_token_adds_then_removes():
    tokens = ["pie|status=paid"]
    tokens = filters_mod.toggle_token(tokens, "pie|status=pending")
    assert tokens == ["pie|status=paid", "pie|status=pending"]
    tokens = filters_mod.toggle_token(tokens, "pie|status=paid")
    assert tokens == ["pie|status=pending"]


# --- between ------------------------------------------------------------------


def test_between_takes_both_ends_to_the_minute():
    """Both ends are in, and a row's seconds are cut: June 30 23:59:40 is in a
    range that ends at June 30 23:59. The column is an instant; the bounds say
    their offset, so the zone it is shown in does not matter."""
    import datetime

    utc = datetime.timezone.utc
    df = pl.DataFrame({"d": [
        datetime.datetime(2026, 5, 31, 23, 59, tzinfo=utc), datetime.datetime(2026, 6, 1, tzinfo=utc),
        datetime.datetime(2026, 6, 30, 23, 59, 40, tzinfo=utc), datetime.datetime(2026, 7, 1, tzinfo=utc),
    ]}).with_columns(pl.col("d").dt.convert_time_zone("Europe/Kyiv"))
    june = filters_mod.normalize(
        [{"column": "d", "op": "between", "values": ["2026-06-01 00:00+00:00", "2026-06-30 23:59Z"]}]
    )
    kept = df.filter(*filters_mod.predicates(june, df.schema))["d"].dt.convert_time_zone("UTC").to_list()
    assert [d.isoformat() for d in kept] == ["2026-06-01T00:00:00+00:00", "2026-06-30T23:59:40+00:00"]


def test_a_relative_range_counts_in_the_viewers_zone_or_its_own():
    import datetime

    from fireflyer import when

    utc = datetime.timezone.utc
    df = pl.DataFrame({"d": [datetime.datetime(2026, 6, 16, 21, 30, tzinfo=utc),   # 00:30 the 17th in Kyiv
                             datetime.datetime(2026, 6, 17, 8, 0, tzinfo=utc)]})
    today = filters_mod.normalize([{"column": "d", "op": "between", "values": ["day", "now"]}])
    at = datetime.datetime(2026, 6, 17, 9, 30, tzinfo=utc)
    with when.viewing("Europe/Kyiv", at):
        assert df.filter(*filters_mod.predicates(today, df.schema)).height == 2
    with when.viewing("UTC", at):
        assert df.filter(*filters_mod.predicates(today, df.schema)).height == 1
        # The filter's own zone wins over the viewer's.
        kyiv = filters_mod.normalize([{"column": "d", "op": "between", "values": ["day", "now"],
                                       "zone": "Europe/Kyiv"}])
        assert df.filter(*filters_mod.predicates(kyiv, df.schema)).height == 2


def test_a_date_in_a_filter_needs_a_time_and_an_offset():
    import datetime

    for bad in ("2026-06-01", "2026-06-01 00:00", "2026-06-01 00:00:00+00:00"):
        with pytest.raises(filters_mod.FilterError, match="needs a time and an offset"):
            filters_mod.normalize([{"column": "d", "op": "between", "values": [bad, "now"]}])
    with pytest.raises(filters_mod.FilterError, match="no time zone"):
        filters_mod.normalize([{"column": "d", "op": "between", "values": ["day", "now"], "zone": "Mars/Base"}])
    # A YAML date (unquoted) arrives as a date: it is refused the same way.
    with pytest.raises(filters_mod.FilterError):
        filters_mod.normalize([{"column": "d", "op": "between", "values": [datetime.date(2026, 6, 1), "now"]}])


def test_between_compares_numbers_numerically():
    """Numeric bounds opt out of the stringify-both-sides rule the other ops
    use — lexicographically "10" < "9", which would silently mis-filter."""
    import polars as pl

    df = pl.DataFrame({"n": [8, 9, 10, 11, 12]})
    f = filters_mod.normalize([{"column": "n", "op": "between", "values": [9, 11]}])
    # Inclusive on numbers: a 9–11 pick means 11 too.
    assert df.filter(*filters_mod.predicates(f, df.columns))["n"].to_list() == [9, 10, 11]


def test_between_on_text_takes_both_ends():
    df = pl.DataFrame({"s": ["a", "m", "n"]})
    f = filters_mod.normalize([{"column": "s", "op": "between", "values": ["a", "m"]}])
    assert df.filter(*filters_mod.predicates(f, df.columns))["s"].to_list() == ["a", "m"]


def test_between_requires_exactly_two_values():
    with pytest.raises(filters_mod.FilterError, match="exactly two values"):
        filters_mod.normalize([{"column": "d", "op": "between", "values": ["a"]}])


def test_compound_token_is_one_selection():
    """A bar segment's token carries both dimensions and toggles as a unit."""
    token = (
        "b|"
        + filters_mod.range_part("day", "2026-06-01 00:00+00:00", "2026-06-30 23:59+00:00")
        + "|"
        + filters_mod.value_part("status", "paid")
    )
    by_col = {f.column: f for f in filters_mod.decode_tokens([token])}
    assert by_col["day"].op == "between"
    assert by_col["status"].values == ("paid",)
    assert filters_mod.toggle_token([token], token) == []      # clears both halves
    # The emitter is still exempt from its own selection.
    assert filters_mod.decode_tokens([token], exclude_emitter="b") == []


def test_value_containing_a_range_separator_still_parses():
    """`=` is tested before `~`, so a value with a tilde isn't mistaken for a
    range."""
    assert filters_mod.decode_tokens(["p|status=a~b"])[0].values == ("a~b",)


@pytest.mark.parametrize(
    "low, high, zone, expected",
    [
        # Whole days read as days, in the zone they are shown in.
        ("2026-02-01 00:00+00:00", "2026-02-28 23:59+00:00", "UTC", "2026-02-01 – 2026-02-28"),
        ("2026-02-01 00:00+02:00", "2026-02-01 23:59+02:00", "Europe/Kyiv", "2026-02-01"),
        # In another zone they are not whole days: the times show.
        ("2026-02-01 00:00+02:00", "2026-02-28 23:59+02:00", "UTC", "2026-01-31 22:00 – 2026-02-28 21:59"),
        # A relative range reads as the dates it means now.
        ("month-1m", "month-1min", "Europe/Kyiv", "2026-05-01 – 2026-05-31"),
    ],
)
def test_a_date_range_reads_in_its_zone(low, high, zone, expected):
    import datetime

    from fireflyer import when

    with when.viewing(zone, datetime.datetime(2026, 6, 17, 9, 30, tzinfo=datetime.timezone.utc)):
        assert filters_mod.Filter("d", "between", (low, high)).values_text == expected


def test_values_text_leaves_other_ops_alone():
    assert filters_mod.Filter("s", "in", ("a", "b")).values_text == "a, b"
    # Trimming is display only — the stored values still round-trip exactly.
    f = filters_mod.Filter("d", "between", ("2026-02-01 00:00+00:00", "x"))
    assert f.values == ("2026-02-01 00:00+00:00", "x")


# --- global quick filters ---------------------------------------------------


def test_a_global_token_carries_any_op_and_any_value_text():
    """Typed, not clicked: it needs `ni`, and values the click syntax reserves
    (`|`, `=`, `~`) must come through intact."""
    token = filters_mod.global_token("status", "ni", ["a|b", "c=d", "e~f"])
    assert token.startswith("*|")
    assert filters_mod.decode_tokens([token]) == [
        filters_mod.Filter("status", "ni", ("a|b", "c=d", "e~f"))
    ]


def test_a_global_filter_applies_to_every_chart():
    """No chart is its emitter, so no chart is exempt from it."""
    token = filters_mod.global_token("status", "in", ["paid"])
    for cid in ("pie", "bar", "anything"):
        assert filters_mod.decode_tokens([token], exclude_emitter=cid) == [
            filters_mod.Filter("status", "in", ("paid",))
        ]
    assert filters_mod.emitted_by([token], "pie") == []


def test_a_global_filter_ands_with_a_crossfilter_on_the_same_column():
    """Clicked `in` values on one column merge (separate clicks accumulate),
    but a typed filter is not one more click — merging it would OR it in."""
    tokens = ["pie|status=paid", filters_mod.global_token("status", "in", ["shipped"])]
    assert filters_mod.decode_tokens(tokens, exclude_emitter="bar") == [
        filters_mod.Filter("status", "in", ("paid",)),
        filters_mod.Filter("status", "in", ("shipped",)),
    ]


def test_global_filters_pair_each_filter_with_its_token():
    """Removing one toggles exactly that token off, so the token comes along."""
    token = filters_mod.global_token("region", "between", ["a", "m"])
    assert filters_mod.global_filters(["pie|status=paid", token]) == [
        (token, filters_mod.Filter("region", "between", ("a", "m")))
    ]


def test_a_malformed_global_token_is_ignored():
    """A hand-edited URL must not take the dashboard down."""
    bad = ["*|not json", '*|{"column":"x","op":"between","values":["1"]}', "*|"]
    assert filters_mod.decode_tokens(bad) == []
    assert filters_mod.global_filters(bad) == []


def test_removing_a_merged_click_filter_drops_every_click_behind_it():
    """Two clicks on one column read as one `in` row; ✕ on it clears both."""
    tokens = ["pie|status=paid", "pie|status=pending", "pie|region=north", "bar|status=x"]
    (f,) = [f for e, f in filters_mod.by_emitter(tokens) if e == "pie" and f.column == "status"]
    assert filters_mod.tokens_behind(tokens, "pie", f) == ["pie|status=paid", "pie|status=pending"]


def test_removing_one_half_of_a_segment_drops_the_whole_selection():
    """A bar segment is one (x, y) selection — the unit a second click clears."""
    token = "bar|" + filters_mod.range_part("day", "2026-06-01 00:00+00:00", "2026-06-01 23:59+00:00") + "|status=paid"
    f = filters_mod.Filter("day", "between", ("2026-06-01 00:00+00:00", "2026-06-01 23:59+00:00"))
    assert filters_mod.tokens_behind([token], "bar", f) == [token]


def test_removing_a_global_filter_drops_only_that_one():
    """Global filters never merge, so two on one column are two rows."""
    a = filters_mod.global_token("status", "in", ["paid"])
    b = filters_mod.global_token("status", "in", ["pending"])
    f = filters_mod.Filter("status", "in", ("paid",))
    assert filters_mod.tokens_behind([a, b], filters_mod.GLOBAL, f) == [a]


def test_a_range_from_an_old_link_is_dropped():
    """A bucket of a link from before dates had a time and an offset."""
    assert filters_mod.decode_tokens(["bar|day~2026-06-01~2026-07-01|status=paid"]) == [
        filters_mod.Filter("status", "in", ("paid",))
    ]


def test_a_global_token_keeps_its_zone():
    token = filters_mod.global_token("d", "between", ["day", "now"], "Europe/Kyiv")
    assert filters_mod.decode_tokens([token]) == [filters_mod.Filter("d", "between", ("day", "now"), "Europe/Kyiv")]
