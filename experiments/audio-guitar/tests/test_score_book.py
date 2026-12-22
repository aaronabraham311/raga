import json

from arrangement.score_book import MODELS, SONGS, build, score_page


def sample():
    return {
        "capo": 2,
        "start": 1.5,
        "bar_seconds": 2,
        "grouping": [2, 2],
        "shapes": {"Am": "x02210", "C": "x32010"},
        "patterns": {"pick": "B 23 D ."},
        "phrases": {"hook": "Am+C@3 -"},
        "sections": [["Verse", "pick", "hook hook"]],
        "guide": "<play gently>",
        "fills": ["optional hammer-on"],
    }


def test_score_shows_expanded_bars_and_escaped_guide():
    html = score_page("Song", "Model", sample())
    assert "Capo 2" in html
    assert "Am · C (slot 3)" in html
    assert "Bar 1 · 0:01.5" in html
    assert "Bar 4 · 0:07.5" in html
    assert html.count('class="measure"') == 4
    assert html.count('<rect class="note-back"') == 16
    assert "&lt;play gently&gt;" in html
    assert "optional hammer-on" in html


def test_build_writes_all_local_pages(tmp_path):
    run = tmp_path / "final"
    output = tmp_path / "scores"
    for model in MODELS:
        folder = run / model
        folder.mkdir(parents=True)
        for song in SONGS:
            (folder / f"{song}.json").write_text(json.dumps({"score": sample()}))
    index = build(run, output)
    assert index == output / "index.html"
    html = index.read_text()
    for model in MODELS:
        for song in SONGS:
            name = f"{song}-{model}.html"
            assert f'href="{name}"' in html
            assert (output / name).is_file()
    assert len(list(output.glob("*.html"))) == 13


def test_tab_matches_rendered_slots_and_relative_frets():
    import re

    from arrangement.score_render import compile_score

    score = sample()
    score["patterns"]["pick"] = "6 23 X ."
    html = score_page("Song", "Model", score)
    events, _ = compile_score(score, 10)
    tabs = re.findall(r'<article class="measure">(.*?)</article>', html)
    marks = set()
    for number, tab in enumerate(tabs):
        for x, y, fret in re.findall(
            r'<rect class="note-back" .*?/><text text-anchor="middle" '
            r'x="([0-9.]+)" y="([0-9.]+)">(.*?)</text>',
            tab,
        ):
            slot = round((float(x) - 15) / 10)
            string = round((float(y) - 13.8) / 6) + 1
            marks.add((number, slot, string, fret))
    rendered = set()
    for time, string, fret, _duration, _ in events:
        position = round((time - score["start"]) / 0.5)
        number, slot = divmod(position, 4)
        rendered.add((number, slot, string, "×" if slot == 2 else str(fret - 2)))
    assert marks == rendered
    assert len(marks) == 16


def test_silent_bar_has_no_strumming_cues_and_clock_rolls_over():
    score = sample()
    score["start"] = 57.99
    html = score_page("Song", "Model", score)
    rest = html.split('class="measure"')[2]
    assert "Bar 2 · 1:00.0" in rest
    assert rest.count('y="50">-</text>') == 4


def test_two_model_book_has_derived_practice_guidance(tmp_path):
    run = tmp_path / "final"
    output = tmp_path / "scores"
    models = {"carbon": "Carbon", "helium": "Helium"}
    score = sample()
    score["patterns"]["pick"] = "B 23 u -"
    score["guide"] = "Misleading claim"
    score["fills"] = ["Unverified optional fill"]
    for model in models:
        folder = run / model
        folder.mkdir(parents=True)
        for song in SONGS:
            (folder / f"{song}.json").write_text(json.dumps({"score": score}))
    index = build(run, output, models=models, authored_notes=False)
    index_html = index.read_text()
    assert "2 arrangers" in index_html
    assert "DeepSeek" not in index_html
    assert len(list(output.glob("*.html"))) == 9

    html = (output / "sakhi-carbon.html").read_text()
    assert "Misleading claim" not in html
    assert "Unverified optional fill" not in html
    assert "1 pluck the lowest sounding string" in html
    assert "2 pinch strings 2, 3 together" in html
    assert "3 brush up lightly" in html
    assert "4 stop ringing notes and rest" in html
