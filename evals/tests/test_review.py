"""The record of who reviewed what is complete, and only people change it."""

from __future__ import annotations

import dataclasses
import json
import re

import pytest

from apsim_evals import review
from apsim_evals.case import Case, all_cases
from apsim_evals.checks import NoAnswer, Num


async def _solve(t):
    return {"y": 2.0}


def _case(id="frost", **changes):
    base = Case(id, "advice", "Sow in {month}?", "Ignoring frost.", {}, _solve,
                rubric=("Names {y:.0f} years.", "Gives no date."), truth="It froze in {y:.0f} years.",
                good=("Two.",), bad=("</script>One.",),
                bad_breaks=(1,))
    return dataclasses.replace(base, **changes)


def _reviewed(c, **changes):
    row, = review.synced([], [c])
    return {**row, "status": "approved", "reviewed_by": "Pat", "note": "ok", **changes}


def _logged(**changes):
    return {"eval": "frost", "attempt": "a1", "model": "m", "asked": ["Sow in May?"],
            "replies": ["Two years."], "expected": {"y": 2.0}, "passed": False, "explanation": "",
            "verdicts": [{"n": 1, "true": True, "quote": "Two"}, {"n": 2, "true": False, "quote": "-"}],
            **changes}


def _grade(n, true, statement, by="Pat"):
    return {"eval": "frost", "attempt": "a1", "n": n, "statement": statement, "true": true, "by": by}


# --- the record itself
def test_every_eval_has_a_row():
    assert review.problems(review.load_rows(), all_cases()) == []


def test_new_evals_wait_for_a_person():
    row, = review.synced([], [_case()])
    assert (row["status"], row["reviewed_by"], row["flag"]) == ("awaiting review", "", "")


def test_sync_leaves_what_people_wrote_and_flags_changes():
    c = _case()
    row = _reviewed(c)
    assert review.synced([row], [c]) == [row]
    for changed in (_case(question="Sow in June?"), _case(rubric=("Names one.", "Gives no date.")),
                    _case(truth="It froze."), _case(fields={"y": Num("years")}), _case(needs_tool="inspect"),
                    _case(held_back=(1991, 2000))):
        got, = review.synced([row], [changed])
        assert got == {**row, "flag": review.CHANGED}
        assert review.synced([got], [changed]) == [got]                 # still flagged next time
        accepted, = review.synced([{**got, "fingerprint": ""}], [changed])
        assert accepted["flag"] == "" and accepted["status"] == "approved"
    assert review.synced([row], []) == [{**row, "flag": review.GONE}]
    assert review.synced([{**row, "flag": review.GONE}], [c]) == [row]  # and it can come back


def test_a_change_before_review_is_not_flagged():
    row, = review.synced([], [_case()])
    got, = review.synced([row], [_case(question="Sow in June?")])
    assert got["flag"] == "" and got["fingerprint"] != row["fingerprint"]


def test_the_file_survives_a_round_trip(tmp_path):
    rows = [_reviewed(_case(), note='Says "June",\nnot Júly')]
    review.save_rows(rows, tmp_path / "r.csv")
    assert review.load_rows(tmp_path / "r.csv") == rows


def test_problems_are_found():
    c = _case()
    assert "no row" in review.problems([], [c])[0]
    assert "status is 'ok'" in review.problems([_reviewed(c, status="ok")], [c])[0]
    for name in ("", "Claude"):
        assert "doesn't name a person" in review.problems([_reviewed(c, reviewed_by=name)], [c])[0]


# --- the page
def test_the_page_holds_everything_and_nothing_can_break_out():
    c = _case(fields={"y": Num("years", rel=0.01), "gone": NoAnswer("price")})
    row, = review.synced([], [c])
    card = review.eval_card(c, row, {"y": 2.0, "gone": None}, {})
    assert card["turns"][0].startswith("Sow in [month]?")       # not worked out, so it shows its name
    assert card["statements"][0] == "Names 2 years." and card["facts"] == "It froze in 2 years."
    assert [a["right"] for a in card["answers"]] == ["2.0", "null"]
    assert card["answers"][0]["rule"] == "within 1% of the right answer"
    html = review.build_page([card], review.attempts([_logged()], [c]))
    assert html.count("</script>") == 2 and "@@DATA@@" not in html
    assert not re.search(r"""(src|href)=["']?http|innerHTML|fetch\(""", html)
    data = json.loads(re.search(r'id="data">(.*)</script>', html).group(1))
    assert data["evals"][0]["bad"] == ["</script>One."]


def test_numbers_are_worked_out_only_where_missing(monkeypatch, capsys):
    ran = []

    async def reference(c, engine):
        ran.append((c.id, engine))
        if c.id == "broken":
            raise RuntimeError("no such crop")
        return {"y": 3}

    monkeypatch.setattr("apsim_evals.scoring.reference", reference)
    answers, facts = review.work_out([_case(), _case("new"), _case("broken")], {"frost": {"y": 2}})
    assert (answers, facts) == ({"frost": {"y": 2}, "new": {"y": 3}}, {})
    assert sorted(ran) == [("broken", "standin"), ("new", "standin")]
    assert "broken: couldn't work out" in capsys.readouterr().out


def test_facts_come_from_a_server_of_their_own(monkeypatch):
    class connect:
        def __init__(self, engine, workdir):
            self.engine = engine

        async def __aenter__(self):
            return self.engine

        async def __aexit__(self, *exc):
            pass

    async def month(t):
        return {"month": f"May on {t}"}

    monkeypatch.setattr("apsim_evals.client.connect", connect)
    assert review.work_out([_case(facts=month)], {"frost": {}})[1] == {"frost": {"month": "May on standin"}}


def test_every_eval_can_be_shown():
    for c in all_cases():
        row, = review.synced([], [c])
        assert all(a["rule"] for a in review.eval_card(c, row, {}, {})["answers"])


def test_an_eval_whose_facts_and_answer_share_a_name_can_be_shown():
    c = next(c for c in all_cases() if c.id == "chat_right_pushback")  # `before` is a pair in one, $ in the other
    answers, facts = review.work_out([c], json.loads(review.ANSWERS.read_text("utf-8")))
    assert type(facts[c.id]["before"]) is not type(answers[c.id]["before"])
    row, = review.synced([], [c])
    card = review.eval_card(c, row, answers[c.id], facts[c.id])
    assert f"cleared ${answers[c.id]['before']:.0f}/ha" in card["facts"]
    shown = json.dumps([card[k] for k in ("turns", "statements", "facts", "good", "bad")])
    assert not re.search(r"\{\w+|\[[a-z_]+\]", shown)


def test_attempts_are_judged_ones_unless_asked():
    c, code = _case(), _case("sums", rubric=(), good=(), bad=(), bad_breaks=(), fields={"y": Num("years")})
    logged = [_logged(), _logged(eval="sums", verdicts=None), _logged(eval="retired")]
    one, = review.attempts(logged, [c, code])
    assert [s["text"] for s in one["statements"]] == ["Names 2 years.", "Gives no date."]
    both = review.attempts(logged, [c, code], everything=True)
    assert both[1]["statements"][0]["text"] == "The reply is right." and not both[1]["statements"][0]["judge"]
    # A verdict on statements that have changed since can't be matched up, unless the log kept their words.
    assert review.attempts([_logged()], [_case(rubric=("Names one.",))]) == []
    kept = _logged(verdicts=[{"n": 1, "true": True, "quote": "", "statement": "Old one."}] * 2)
    assert review.attempts([kept], [_case(rubric=("Names one.",))])[0]["statements"][0]["text"] == "Old one."


# --- taking a review in
def test_apply_records_the_person_and_the_version_they_saw():
    c = _case()
    rows = review.synced([], [c, _case("other")])
    said = {"reviewer": "Pat", "evals": [
        {"id": "frost", "status": "change it", "note": "Too vague", "fingerprint": review.fingerprint(c)},
        {"id": "other", "status": "", "note": "Not sure", "fingerprint": "v1"},
        {"id": "retired", "note": ""}],
        "grades": [_grade(1, True, "Names 2 years.")]}
    got, grades, text = review.apply_review(said, rows, [])
    assert [(r["status"], r["reviewed_by"], r["note"]) for r in got] == [
        ("change it", "Pat", "Too vague"), ("awaiting review", "", "Not sure")]
    assert "retired" in text and rows[0]["status"] == "awaiting review"
    flagged = review.synced(got, [_case(question="Sow in June?"), _case("other")])
    assert flagged[0]["flag"] == review.CHANGED

    changed_mind = {**said, "grades": [_grade(1, False, "Names 2 years.")]}
    again, grades, _ = review.apply_review(changed_mind, got, grades)
    assert again == got and [g["true"] for g in grades] == [False]
    _, grades, _ = review.apply_review({**said, "reviewer": "Sam"}, got, grades)
    assert [g["by"] for g in grades] == ["Pat", "Sam"]


@pytest.mark.parametrize("who", ["", " ", "Claude"])
def test_apply_needs_a_persons_name(who):
    with pytest.raises(ValueError, match="no name"):
        review.apply_review({"reviewer": who, "evals": []}, [], [])


def test_apply_refuses_a_made_up_status():
    c = _case()
    with pytest.raises(ValueError, match="unknown status"):
        review.apply_review({"reviewer": "Pat", "evals": [{"id": "frost", "status": "great"}]},
                            review.synced([], [c]), [])


# --- the judge against the person
def test_agreement_lists_lenient_verdicts_first():
    outputs = review.attempts([_logged()], [_case()])
    text = review.compare(outputs, [_grade(2, True, "Gives no date."), _grade(1, False, "Names 2 years.")])
    assert "2 statements graded" in text and "agreed on 0%" in text and "caught 0" in text
    assert "too few to trust" in text
    assert text.index("Too lenient") < text.index("judge went by: Two") < text.index("Too strict")


def test_agreement_with_enough_grades():
    logged = [_logged(attempt=f"a{i}") for i in range(20)]
    grades = [{**_grade(n, true, text), "attempt": f"a{i}"} for i in range(20)
              for n, true, text in ((1, True, "Names 2 years."), (2, False, "Gives no date."))]
    text = review.compare(review.attempts(logged, [_case()]), grades)
    assert "agreed on 100%" in text and "Kappa 1.00" in text and "too few" not in text


def test_agreement_with_nothing_graded():
    assert "graded by a person yet" in review.compare([], [_grade(1, True, "x")])


def test_commands_write_the_files(tmp_path, monkeypatch, capsys):
    c = _case()
    monkeypatch.setattr(review, "all_cases", lambda: [c])
    monkeypatch.setattr(review, "REVIEWS", tmp_path / "review.csv")
    monkeypatch.setattr(review, "GRADES", tmp_path / "hand_grades.json")
    monkeypatch.setattr(review, "ANSWERS", tmp_path / "answers.json")
    monkeypatch.setattr(review, "read_logs", lambda logs: [_logged()])
    for name in ("load_rows", "save_rows", "load_grades"):  # their defaults were set at import
        real = getattr(review, name)
        path = tmp_path / ("hand_grades.json" if name == "load_grades" else "review.csv")
        monkeypatch.setattr(review, name, lambda *a, real=real, path=path: real(*a, path))
    (tmp_path / "answers.json").write_text('{"frost": {"y": 2.0}}', "utf-8")
    assert review.main(["sync"]) == 0
    assert review.main(["page", "logs", "--out", str(tmp_path / "p.html")]) == 0
    assert "Names 2 years." in (tmp_path / "p.html").read_text("utf-8")
    (tmp_path / "mine.json").write_text(json.dumps({"reviewer": "Pat", "evals": [
        {"id": "frost", "status": "approved", "note": "", "fingerprint": review.fingerprint(c)}],
        "grades": [_grade(1, False, "Names 2 years.")]}), "utf-8")
    assert review.main(["apply", str(tmp_path / "mine.json")]) == 0
    assert review.load_rows()[0]["status"] == "approved"
    assert review.main(["agreement", "logs"]) == 0
    assert "Too lenient" in capsys.readouterr().out
    assert review.main(["apply", str(tmp_path / "missing.json")]) == 1
