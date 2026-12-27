"""Which saved choices a container's own environment will undo when it next starts."""

from app.config_loader import find_settings_undone_at_restart

STOCK_COMPOSE = {
    "FRIGATE__FRIGATE_URL": "http://frigate:5000",
    "FRIGATE__MQTT_SERVER": "mqtt",
    "FRIGATE__MQTT_PASSWORD": "",
}
AT_START = {
    "frigate": {"frigate_url": "http://frigate:5000", "mqtt_server": "mqtt", "mqtt_password": "", "camera": []},
    "date_format": "locale",
}


def _with(**frigate):
    return {**AT_START, "frigate": {**AT_START["frigate"], **frigate}}


def test_an_address_corrected_in_the_app_is_undone_by_the_compose_file():
    current = _with(frigate_url="http://192.0.2.10:5000")

    assert find_settings_undone_at_restart(current, AT_START, STOCK_COMPOSE) == ["FRIGATE__FRIGATE_URL"]


def test_nothing_is_undone_while_the_app_agrees_with_the_environment():
    assert find_settings_undone_at_restart(AT_START, AT_START, STOCK_COMPOSE) == []


def test_a_choice_the_environment_does_not_make_is_kept():
    current = {**_with(camera=["feeder"]), "date_format": "ymd"}

    assert find_settings_undone_at_restart(current, AT_START, STOCK_COMPOSE) == []


def test_a_variable_set_to_nothing_undoes_a_saved_password_too():
    # Compose passes MQTT_PASSWORD through as an empty value, and an empty value still wins.
    current = _with(mqtt_password="typed-in-the-wizard")

    undone = find_settings_undone_at_restart(current, AT_START, STOCK_COMPOSE)

    assert undone == ["FRIGATE__MQTT_PASSWORD"]


def test_the_variable_named_is_the_one_that_is_set():
    at_start = {"classification": {"inference_provider": "cuda"}}
    current = {"classification": {"inference_provider": "auto"}}
    legacy = {"CLASSIFICATION__INFERENCE_PROVIDER": "", "CLASSIFICATION__USE_CUDA": "true"}

    assert find_settings_undone_at_restart(current, at_start, legacy) == ["CLASSIFICATION__USE_CUDA"]
    assert find_settings_undone_at_restart(
        current, at_start, {**legacy, "CLASSIFICATION__INFERENCE_PROVIDER": "cuda"}
    ) == ["CLASSIFICATION__INFERENCE_PROVIDER"]


def test_an_older_variable_that_a_saved_value_outranks_is_not_named():
    # RECORDING_FRAME_READY_SECONDS only fills in the default; config.json wins over it.
    at_start = _with(recording_frame_delay_seconds=12)
    current = _with(recording_frame_delay_seconds=20)

    assert find_settings_undone_at_restart(current, at_start, {"RECORDING_FRAME_READY_SECONDS": "12"}) == []


def test_the_same_value_tidied_by_a_save_is_not_a_change():
    at_start = {
        "frigate": {"frigate_url": "http://frigate:5000/", "refill_topic": " feeder/refill "},
        "ha_weather": {"base_url": ""},
    }
    current = {
        "frigate": {"frigate_url": "http://frigate:5000", "refill_topic": "feeder/refill"},
        "ha_weather": {"base_url": None},
    }
    environ = {
        "FRIGATE__FRIGATE_URL": "http://frigate:5000/",
        "FRIGATE__REFILL_TOPIC": " feeder/refill ",
        "HA_WEATHER__BASE_URL": "",
    }

    assert find_settings_undone_at_restart(current, at_start, environ) == []


def test_a_space_or_slash_that_is_used_as_set_is_a_real_change():
    at_start = _with(mqtt_server=" mqtt ", mqtt_password="secret/", main_topic="frigate/")
    current = _with(mqtt_server="mqtt", mqtt_password="secret", main_topic="frigate")
    environ = {"FRIGATE__MQTT_SERVER": " mqtt ", "FRIGATE__MQTT_PASSWORD": "secret/", "FRIGATE__MAIN_TOPIC": "frigate/"}

    assert find_settings_undone_at_restart(current, at_start, environ) == [
        "FRIGATE__MAIN_TOPIC",
        "FRIGATE__MQTT_PASSWORD",
        "FRIGATE__MQTT_SERVER",
    ]


def test_an_empty_variable_is_named_where_it_is_the_one_that_wins():
    at_start = {"classification": {"inference_provider": "cpu", "strict_non_finite_output": False}}
    current = {"classification": {"inference_provider": "auto", "strict_non_finite_output": True}}
    environ = {
        "CLASSIFICATION__INFERENCE_PROVIDER": "",
        "CLASSIFICATION__USE_CUDA": "",
        "CLASSIFICATION__STRICT_NON_FINITE_OUTPUT": "",
        "CLASSIFIER_STRICT_NON_FINITE_OUTPUT": "true",
    }

    assert find_settings_undone_at_restart(current, at_start, environ) == [
        "CLASSIFICATION__STRICT_NON_FINITE_OUTPUT",
        "CLASSIFICATION__USE_CUDA",
    ]
