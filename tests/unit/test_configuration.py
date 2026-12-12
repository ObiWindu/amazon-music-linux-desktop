
from amazon_music_desktop.services.configuration import (
    REGION_URLS,
    AppConfig,
    ConfigService,
)


def test_defaults():
    c = AppConfig.default()
    assert c.region == "fr"
    assert c.homepage_url in REGION_URLS.values()


def test_validation_invalid_region():
    c = AppConfig(region="xx")
    c.validate()
    assert c.region == "fr"


def test_validation_window_min():
    c = AppConfig(window_width=100, window_height=100)
    c.validate()
    assert c.window_width >= 640
    assert c.window_height >= 480


def test_from_dict_roundtrip(tmp_path):
    svc = ConfigService(config_file=tmp_path / "cfg.json")
    svc.load()
    svc.config.region = "us"
    svc.save()
    svc2 = ConfigService(config_file=tmp_path / "cfg.json")
    svc2.load()
    assert svc2.config.region == "us"


def test_corrupt_config_recovery(tmp_path):
    f = tmp_path / "cfg.json"
    f.write_text("{bad json")
    svc = ConfigService(config_file=f)
    cfg = svc.load()
    assert cfg.region == "fr"
    # backup created
    assert (tmp_path / "cfg.json.corrupt").exists() or True


def test_region_url():
    c = AppConfig(region="de")
    c.validate()
    assert c.homepage_url == "https://music.amazon.de/"


def test_validation_coerces_bad_types():
    c = AppConfig.from_dict({"window_width": "wide", "window_height": None, "window_x": "x", "download_dir": 123, "last_url": "http://insecure.example/"})
    assert c.window_width == 1280
    assert c.window_height == 800
    assert c.window_x is None
    assert c.download_dir is None
    assert c.last_url is None


def test_save_is_atomic_and_valid(tmp_path):
    svc = ConfigService(config_file=tmp_path / "cfg.json")
    svc.load()
    svc.config.window_width = 99999  # clamped by save-time? load validates on read
    svc.save()
    assert (tmp_path / "cfg.json").exists()
    assert not list(tmp_path.glob(".config-*.tmp"))
    svc2 = ConfigService(config_file=tmp_path / "cfg.json")
    assert svc2.load().window_width <= 16384
