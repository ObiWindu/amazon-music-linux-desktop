from amazon_music_desktop.services.logging_service import redact_text, redact_value, sanitize_url


def test_redact_password():
    out = redact_text("password=secret123")
    assert "secret123" not in out


def test_redact_token():
    out = redact_text("token=abc.def")
    assert "abc.def" not in out


def test_sanitize_url_strips_query():
    url = "https://music.amazon.fr/?token=secret&x=1"
    out = sanitize_url(url)
    assert "token" not in out
    assert "secret" not in out


def test_redact_nested_dict_by_sensitive_key():
    out = redact_value({"a": {"access_token": "sekret", "list": [{"password": "hunter2"}, "token=abc"]}})
    assert "sekret" not in str(out)
    assert "hunter2" not in str(out)
    assert "abc" not in str(out)


def test_redact_url_query_secrets_in_free_text():
    out = redact_text("GET https://x.test/p?access_token=zzz999&ok=1 failed")
    assert "zzz999" not in out
    assert "ok=1" in out


def test_redact_quoted_values_and_exception_text():
    exc = RuntimeError('login failed: password="p@ss w0rd" token=tok123')
    out = redact_text(str(exc))
    assert "p@ss" not in out
    assert "tok123" not in out


def test_redact_authorization_bearer_and_cookie_header():
    assert "abc123" not in redact_text("Authorization: Bearer abc123")
    assert "sess=xyz" not in redact_text("Cookie: sess=xyz; other=1")


def test_redact_diagnostics_event_details_nested():
    from amazon_music_desktop.browser.playback_diagnostics import PlaybackDiagnostics

    diag = PlaybackDiagnostics()
    diag.record_media_error("boom", headers={"Authorization": "Bearer leakme", "x": "ok"})
    report = diag.to_report()
    assert "leakme" not in report
