"""#177: an interim that lags behind the final, and a complete last turn."""

from talktype import gemini as g


def interim(text):
    return {"serverContent": {"interimInputTranscription": {"text": text}}}


def final(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


TURN_COMPLETE = {"serverContent": {"turnComplete": True}}


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_an_interim_that_lags_behind_the_final_is_not_a_contradiction():
    assert g.completion(["We have to get"], "We have to") == ""
    assert g.completion(["We have to get"], "we, have to") == ""
    assert g.completion(["We have to get"], "We have two") is None  # a word differs
    assert g.completion(["We have to get"], "We have to go on") is None


def test_a_lagging_interim_adds_nothing_and_is_not_uncertain():
    logs = []
    t = g.Transcript(grace=0, quiet=0, now=Clock(), log=logs.append)
    t.handle(interim("We have to"))
    t.handle(interim("We have to get"))
    t.handle(final("We have to get"))
    t.handle(interim("We have to"))  # lags behind the final
    assert t.feed(TURN_COMPLETE) == [("", True)]
    assert not t.uncertain and logs == []


def _complete_last_turn(clock):
    t = g.Transcript(grace=0.5, quiet=2, done_quiet=0.6, now=clock)
    t.handle(interim("We have"))
    t.handle(interim("We have to get"))
    assert t.handle(final("We have to get")) == " We have to get"
    t.feed({"serverContent": {"generationComplete": True}})
    t.feed({"voiceActivity": {"type": "ACTIVITY_END"}})
    return t


def test_a_complete_last_turn_waits_only_the_short_time_and_is_not_uncertain():
    clock = Clock()
    t = _complete_last_turn(clock)
    t.committing()  # audioStreamEnd: nothing follows
    clock.now += 0.5
    assert not t.done()  # words may still be in flight
    clock.now += 0.2
    assert t.done() and not t.uncertain  # 0.7 s, not 2 s
    assert t.flush() == ""


def test_a_late_final_without_an_interim_within_the_short_wait_is_written():
    clock = Clock()
    t = _complete_last_turn(clock)
    t.committing()
    clock.now += 0.3
    assert not t.done()
    assert t.handle(final("and more")) == " and more"  # no interim announced it
    assert not t.done()  # the normal grace for the turn's end applies now
    assert t.handle(TURN_COMPLETE) == ""
    assert t.done() and not t.uncertain
    assert t.flush() == ""


def test_a_late_interim_ends_the_short_wait():
    clock = Clock()
    t = _complete_last_turn(clock)
    t.committing()
    t.handle(interim("and"))
    clock.now += 1.0
    assert not t.done()  # the quiet wait (2 s), not the short one
    clock.now += 1.1
    assert t.done() and t.uncertain


def test_an_interim_after_the_last_turn_end_keeps_the_wait():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.handle(final("One."))
    t.feed(TURN_COMPLETE)
    t.handle(interim("and two"))  # the next turn began
    t.committing()
    assert not t.done()
    clock.now += 2.1
    assert t.done() and t.uncertain


def test_a_late_turn_end_for_earlier_speech_does_not_shorten_the_wait():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, done_quiet=0.6, now=clock)
    t.handle(final("One."))
    t.feed(TURN_COMPLETE)
    t.feed(TURN_COMPLETE)  # a late end for that speech; a new phrase has begun
    t.committing()
    clock.now += 0.7
    assert not t.done()  # not the short wait: no text closed this end
    clock.now += 1.4
    assert t.done() and t.uncertain


def test_the_short_wait_logs_counts_only_once_answered():
    clock = Clock()
    logs = []
    t = g.Transcript(grace=0.5, quiet=2, done_quiet=0.6, now=clock, log=logs.append)
    t.handle(final("One two."))
    t.feed(TURN_COMPLETE)
    t.handle(final("three"))
    t.feed(TURN_COMPLETE)
    t.committing()
    clock.now += 0.7
    assert t.done() and t.done()
    assert logs == [
        "gemini: answered after the short wait (2 turns, 3 words), nothing after the last turn"
    ]


def test_an_activity_start_after_a_completed_turn_gives_the_normal_wait():
    clock = Clock()
    t = _complete_last_turn(clock)
    t.feed({"voiceActivity": {"type": "ACTIVITY_START"}})  # new speech, no text yet
    t.committing()
    clock.now += 0.7
    assert not t.done()  # not the short wait
    clock.now += 1.4
    assert t.done() and t.uncertain


def test_an_empty_final_after_the_end_does_not_settle_or_make_it_uncertain():
    clock = Clock()
    t = _complete_last_turn(clock)
    t.committing()
    t.handle(final("   "))
    assert t.final_commit == "sent"
    clock.now += 0.7
    assert t.done() and not t.uncertain


def test_an_empty_final_alone_is_no_text_after_the_end():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)
    t.committing()
    t.handle(final(""))
    assert t.final_commit == "sent" and not t.heard_after_end
    t.feed(TURN_COMPLETE)  # an earlier turn's end: not the answer
    assert not t.done()


def test_done_quiet_defaults_to_quiet_not_to_zero():
    clock = Clock()
    t = g.Transcript(grace=0.5, quiet=2, now=clock)  # done_quiet not given
    t.handle(final("One."))
    t.feed(TURN_COMPLETE)
    t.committing()
    assert not t.done()
    clock.now += 2.1
    assert t.done() and not t.uncertain
