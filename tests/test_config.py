import pytest

from shared.config import ConfigError, load_config


def write(tmp_path, body):
    p = tmp_path / "c.yaml"
    p.write_text(body, encoding="utf-8")
    return p


def test_repo_config_loads_and_is_dry_run():
    cfg = load_config()
    assert cfg.armed is False
    assert cfg.max_orders == 1
    assert cfg.max_price == 100
    assert "iPad" in cfg.keywords


def test_armed_in_file_is_ignored_without_cli_flag(tmp_path):
    p = write(tmp_path, "keywords: [iPad]\narmed: true\n")
    assert load_config(p).armed is False
    assert load_config(p, arm=True).armed is True


def test_defaults_when_missing(tmp_path):
    cfg = load_config(write(tmp_path, "keywords: [iPad]\n"))
    assert (cfg.max_price, cfg.max_orders, cfg.poll_interval_ms, cfg.step_timeout_ms) == (100, 1, 50, 3000)


@pytest.mark.parametrize("body", [
    "keywords: []\n",
    "keywords: ['  ']\n",
    "keywords: [iPad]\nmax_price: 0\n",
    "keywords: [iPad]\nmax_price: -5\n",
    "keywords: [iPad]\nmax_price: abc\n",
    "keywords: [iPad]\narmed: 'false'\n",
    "keywords: [iPad]\nmax_orders: 2\n",
    "keywords: [iPad]\nmax_orders: 0\n",
    "keywords: [iPad]\npoll_interval_ms: 0\n",
    "keywords: [iPad]\nstep_timeout_ms: 1.5\n",
    "- just\n- a list\n",
])
def test_invalid_configs_rejected(tmp_path, body):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, body))


def test_single_keyword_string(tmp_path):
    assert load_config(write(tmp_path, "keywords: iPad\n")).keywords == ("iPad",)


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml")
