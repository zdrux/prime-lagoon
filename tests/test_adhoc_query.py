from app.services.adhoc_query import _ensure_loki_log_type


def test_injects_log_type_into_simple_selector():
    q = 'sum(bytes_over_time({kubernetes_namespace_name=~".+"}[1d])) / 1073741824'
    assert _ensure_loki_log_type(q, "application") == (
        'sum(bytes_over_time({log_type="application", kubernetes_namespace_name=~".+"}[1d])) / 1073741824'
    )


def test_does_not_duplicate_existing_log_type():
    q = 'sum(bytes_over_time({log_type="application", kubernetes_namespace_name="cah"}[5m]))'
    assert _ensure_loki_log_type(q, "application") == q

    q_regex = '{kubernetes_namespace_name="cah", log_type=~"application|infrastructure"}'
    assert _ensure_loki_log_type(q_regex, "application") == q_regex


def test_handles_empty_selector_and_multiple_selectors():
    assert _ensure_loki_log_type("{}", "infrastructure") == '{log_type="infrastructure"}'
    q = 'sum(rate({app="a"}[5m])) / sum(rate({log_type="audit", app="b"}[5m]))'
    assert _ensure_loki_log_type(q, "audit") == (
        'sum(rate({log_type="audit", app="a"}[5m])) / sum(rate({log_type="audit", app="b"}[5m]))'
    )


def test_ignores_braces_inside_quoted_strings_and_regex_quantifiers():
    q = 'sum(bytes_over_time({kubernetes_namespace_name=~"[a-z]{2,4}"}[5m]))'
    assert _ensure_loki_log_type(q, "application") == (
        'sum(bytes_over_time({log_type="application", kubernetes_namespace_name=~"[a-z]{2,4}"}[5m]))'
    )

    q_line = '{app="foo"} |= "{not_a_selector}" | line_format "{{.msg}}"'
    assert _ensure_loki_log_type(q_line, "application") == (
        '{log_type="application", app="foo"} |= "{not_a_selector}" | line_format "{{.msg}}"'
    )

    q_val = '{app="x,log_type=y"}'
    assert _ensure_loki_log_type(q_val, "application") == (
        '{log_type="application", app="x,log_type=y"}'
    )
