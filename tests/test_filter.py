from morning_brief.filter import apply_exclusions, scrub_brief, strip_bodies


def test_drops_topics_and_senders_before_the_model():
    bundle = {
        "yesterday": {
            "email": [
                {"from": "teammate@example.com", "subject": "Launch checklist"},
                {"from": "newsletter@example.com", "subject": "Weekly digest"},
                {"from": "clinic@example.com", "subject": "Annual health appointments"},
            ]
        },
        "today": {
            "calendar": [
                {"time": "11:00 AM", "title": "Design review"},
                {"time": "4:00 PM", "title": "Family finances review"},
            ]
        },
        "unavailable": [],
    }
    cleaned = apply_exclusions(
        bundle,
        ["health appointments", "family finances"],
        ["newsletter@example.com"],
    )
    subjects = [item["subject"] for item in cleaned["yesterday"]["email"]]
    titles = [item["title"] for item in cleaned["today"]["calendar"]]
    assert subjects == ["Launch checklist"]
    assert titles == ["Design review"]


def test_minimal_data_strips_bodies_only():
    bundle = {
        "yesterday": {"email": [{"subject": "Launch checklist", "snippet": "secret body text", "from": "a@example.com"}]},
        "today": {},
    }
    stripped = strip_bodies(bundle)
    assert "snippet" not in stripped["yesterday"]["email"][0]
    assert stripped["yesterday"]["email"][0]["subject"] == "Launch checklist"
    assert bundle["yesterday"]["email"][0]["snippet"] == "secret body text"


def test_scrub_removes_output_without_naming_the_topic():
    brief = {
        "theme": "A steady morning",
        "yesterday": ["The design review went well.", "Remember the health appointments at four."],
        "today_schedule": [{"time": "11:00 AM", "item": "Design review"}],
        "today_loose_ends": ["Reply to the launch checklist"],
        "lens": ["Keep attention on the design review."],
        "practices": [{"title": "Before the review.", "body": "Write one outcome."}],
        "source_notes": [],
    }
    cleaned, dropped = scrub_brief(brief, ["health appointments"])
    assert dropped == 1
    assert all("health" not in paragraph.lower() for paragraph in cleaned["yesterday"])
    assert "Design review" in cleaned["today_schedule"][0]["item"]
