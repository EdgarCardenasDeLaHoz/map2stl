"""The on-read passes of city_data (survey fill, roof shapes) are memoised once per
footprint set, and concurrent readers share one computation."""
import threading
import time

from app.server.core.city import city_data


def test_concurrent_callers_compute_once():
    memo, calls = {}, []

    def compute():
        calls.append(1)
        time.sleep(0.2)
        return "done"

    out = []
    threads = [threading.Thread(target=lambda: out.append(city_data._memoised(memo, ("k",), compute)))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert out == ["done"] * 4 and len(calls) == 1
    assert city_data._memoised(memo, ("k",), compute) == "done" and len(calls) == 1


def test_memo_keeps_the_newest_entries():
    memo = {}
    for i in range(city_data._MEMO_SIZE + 2):
        city_data._memoised(memo, (i,), lambda i=i: i)
    assert list(memo) == [(i,) for i in range(2, city_data._MEMO_SIZE + 2)]


def _payload(h):
    feat = {"type": "Feature", "properties": {"height_m": h},
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}
    return {"buildings": {"type": "FeatureCollection", "features": [feat]},
            "roads": {"type": "FeatureCollection", "features": []}}


# Test names start with test_survey_fill: conftest stubs with_survey_heights for the others.
def test_survey_fill_is_memoised_and_keyed_on_the_footprints(monkeypatch):
    city_data._survey_memo.clear()
    calls = []

    def fake_fill(payload, bbox):
        calls.append(bbox)
        return dict(payload), {"filled": 1}

    monkeypatch.setattr(city_data, "fill_layer_heights", fake_fill)
    a = city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    b = city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    assert len(calls) == 1 and a["survey_fill"] == b["survey_fill"] == {"filled": 1}
    assert "roads" in b                                        # the other layers come from the payload
    city_data.with_survey_heights(_payload(6), 1, 0, 1, 0)     # a changed height is a new key
    assert len(calls) == 2
    city_data._survey_memo.clear()


def test_survey_fill_failure_is_retried(monkeypatch):
    city_data._survey_memo.clear()
    calls = []

    def fake_fill(payload, bbox):
        calls.append(1)
        return dict(payload), {"error": "WCS down"}

    monkeypatch.setattr(city_data, "fill_layer_heights", fake_fill)
    city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    assert len(calls) == 2
    city_data._survey_memo.clear()


def test_survey_fill_result_survives_a_restart_on_disk(monkeypatch):
    city_data._survey_memo.clear()
    calls = []

    def fake_fill(payload, bbox):
        calls.append(1)
        out = dict(payload)
        out["buildings"] = {**payload["buildings"], "measured": True}
        return out, {"filled": 1}

    monkeypatch.setattr(city_data, "fill_layer_heights", fake_fill)
    a = city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    city_data._survey_memo.clear()                               # a server restart
    b = city_data.with_survey_heights(_payload(5), 1, 0, 1, 0)
    assert len(calls) == 1
    assert b["buildings"] == a["buildings"] and b["survey_fill"] == {"filled": 1}
    city_data._survey_memo.clear()
