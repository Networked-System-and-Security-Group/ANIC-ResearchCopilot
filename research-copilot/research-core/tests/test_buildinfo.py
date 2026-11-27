from research_core import buildinfo


def test_build_info_from_env(monkeypatch):
    buildinfo.build_info.cache_clear()
    monkeypatch.setenv("RC_BUILD_COMMIT", "abc1234567")
    monkeypatch.setenv("RC_BUILD_DIRTY", "1")
    info = buildinfo.build_info()
    assert info["commit"] == "abc1234567" and info["dirty"] is True and info["version"]
    buildinfo.build_info.cache_clear()
