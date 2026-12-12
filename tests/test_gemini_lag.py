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


def test_a_complete_last_turn_is_answered_at_once_by_the_stream_end():
    t = g.Transcript(grace=0.5, quiet=2, now=Clock())
    t.handle(interim("We have"))
    t.handle(interim("We have to get"))
    assert t.handle(final("We have to get")) == " We have to get"
    t.feed({"serverContent": {"generationComplete": True}})
    t.feed({"voiceActivity": {"type": "ACTIVITY_END"}})
    t.committing()  # audioStreamEnd: nothing follows
    assert t.done() and not t.uncertain  # no clock advance
    assert t.flush() == ""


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
