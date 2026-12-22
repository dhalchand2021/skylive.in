"""Evidence selector (#1661): pure, deterministic, over accepted frames."""

from freefall.brain.evidence import ActionEvidence, select
from freefall.types import DisplayGeometry, Frame

W, H = 1280, 800
D1 = DisplayGeometry(display_id=1, x=0, y=0, width_pt=1440, height_pt=900)
D2 = DisplayGeometry(display_id=2, x=1440, y=0, width_pt=1920, height_pt=1080)


def f(seq, t=None, *, changed=True, display=D1, diff=50.0):
    return Frame(
        jpeg=b"j", width=W, height=H, t=seq if t is None else t, seq=seq, display=display, changed=changed, diff=diff
    )


def roles(packet):
    return {p.seq: p.role for p in packet.frames}


def test_ordinary_turn_sends_current_only():
    ring = [f(1), f(2), f(3)]
    packet = select(current=ring[-1], ring=ring, limit=4)
    assert [p.seq for p in packet.frames] == [3]
    assert roles(packet) == {3: "current"} and not packet.reduced


def test_action_verification_picks_baseline_and_effect():
    base, eff, cur = f(4), f(6), f(7)
    a = ActionEvidence(action_id="2.1", command="click 10 10", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6)
    packet = select(current=cur, ring=[base, eff, cur], actions=[a], limit=4)
    assert roles(packet) == {4: "baseline", 6: "effect", 7: "current"}
    assert all(p.action_id == "2.1" for p in packet.frames if p.role != "current")
    assert packet.picks_log.count("a2.1") == 2


def test_missing_baseline_still_labels_the_effect():
    eff, cur = f(6), f(7)
    a = ActionEvidence(
        action_id="1.1", command="press return", dispatched_t=5.0, baseline_seq=3, first_reaction_seq=6
    )  # seq 3 fell out of the ring
    packet = select(current=cur, ring=[eff, cur], actions=[a], limit=4)
    assert roles(packet) == {6: "effect", 7: "current"}


def test_missing_effect_leaves_current_alone():
    base, cur = f(4), f(7)
    a = ActionEvidence(
        action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=9
    )  # not in the ring
    packet = select(current=cur, ring=[base, cur], actions=[a], limit=4)
    assert [p.seq for p in packet.frames] == [7]


def test_unacknowledged_action_fabricates_no_effect():
    base, late, cur = f(4), f(6), f(7)
    a = ActionEvidence(
        action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6, outcome="unknown"
    )
    packet = select(current=cur, ring=[base, late, cur], actions=[a], limit=4)
    assert [p.seq for p in packet.frames] == [7]
    assert "not acknowledged" in packet.frames[-1].reason


def test_heartbeat_cursor_and_animation_are_not_evidence():
    # A changed frame that is not tied to an action and not named an anomaly
    # is never promoted; only the newest frame is `current`.
    heartbeat, cursor, anim, cur = f(3, diff=1.0), f(5, diff=2.0), f(6, diff=9.0), f(7)
    packet = select(current=cur, ring=[heartbeat, cursor, anim, cur], limit=4)
    assert [p.seq for p in packet.frames] == [7]


def test_cross_display_and_moved_geometry_never_combine():
    base = f(4, display=D2)  # other display
    moved = DisplayGeometry(display_id=1, x=100, y=0, width_pt=1440, height_pt=900)
    eff = f(6, display=moved)  # the display moved since
    cur = f(7)
    a = ActionEvidence(action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6)
    packet = select(current=cur, ring=[base, eff, cur], actions=[a], limit=4)
    assert [p.seq for p in packet.frames] == [7]


def test_anomaly_frame_is_labeled():
    base, anomaly, cur = f(4), f(6), f(7)
    packet = select(current=cur, ring=[base, anomaly, cur], anomalies=[anomaly], limit=4)
    assert roles(packet) == {6: "anomaly", 7: "current"}
    assert "unexpected change" in packet.frames[0].reason


def test_unchanged_frame_cannot_be_an_anomaly():
    cur = f(7)
    packet = select(current=cur, ring=[cur, f(6, changed=False)], anomalies=[f(6, changed=False)], limit=4)
    assert [p.seq for p in packet.frames] == [7]


def test_limit_one_degrades_to_current():
    base, eff, cur = f(4), f(6), f(7)
    a = ActionEvidence(action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6)
    packet = select(current=cur, ring=[base, eff, cur], actions=[a], limit=1)
    assert [p.seq for p in packet.frames] == [7] and packet.reduced


def test_limit_two_never_splits_a_pair():
    base, eff, cur = f(4), f(6), f(7)
    a = ActionEvidence(action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6)
    packet = select(current=cur, ring=[base, eff, cur], actions=[a], limit=2)
    # baseline+effect would split the pair; the lone effect does not fit either -> current only
    assert [p.seq for p in packet.frames] == [7] and packet.reduced
    packet = select(current=cur, ring=[base, eff, cur], actions=[a], limit=3)
    assert roles(packet) == {4: "baseline", 6: "effect", 7: "current"}


def test_two_actions_the_newest_evidence_wins_the_limit():
    b1, e1, b2, e2, cur = f(2), f(3), f(5), f(6), f(7)
    a1 = ActionEvidence(action_id="1.1", command="click 1 1", dispatched_t=2.5, baseline_seq=2, first_reaction_seq=3)
    a2 = ActionEvidence(action_id="1.2", command="type hi", dispatched_t=4.5, baseline_seq=5, first_reaction_seq=6)
    packet = select(current=cur, ring=[b1, e1, b2, e2, cur], actions=[a1, a2], limit=3)
    assert roles(packet) == {5: "baseline", 6: "effect", 7: "current"}


def test_selection_is_deterministic_and_logged():
    base, eff, cur = f(4), f(6), f(7)
    a = ActionEvidence(action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=6)
    args = dict(current=cur, ring=[base, eff, cur], actions=[a], limit=4)
    p1, p2 = select(**args), select(**args)
    assert p1 == p2
    assert "4:baseline(a1.1)" in p1.picks_log and "7:current" in p1.picks_log


def test_effect_that_is_the_current_frame_merges_roles():
    base, cur = f(4), f(7)
    a = ActionEvidence(
        action_id="1.1", command="click 1 1", dispatched_t=5.0, baseline_seq=4, first_reaction_seq=7
    )  # effect IS the current frame
    packet = select(current=cur, ring=[base, cur], actions=[a], limit=4)
    assert roles(packet) == {4: "baseline", 7: "current"}
    assert "effect" in packet.frames[-1].reason
