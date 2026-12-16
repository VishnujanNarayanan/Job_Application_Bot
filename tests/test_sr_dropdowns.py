"""SmartRecruiters lists whose options never hold still (Tieto, 2026-12-16)."""

from src.atsapply import apply as A


class Keys:
    def __init__(self):
        self.pressed = []

    def press(self, k):
        self.pressed.append(k)


class Page:
    def __init__(self):
        self.keyboard = Keys()


class Box:
    def __init__(self):
        self.value = ""

    def input_value(self):
        return self.value

    def fill(self, text):
        self.value = text


class Item:
    def __init__(self, box, text, refuses):
        self.box, self.text, self.refuses = box, text, refuses

    def click(self, timeout=None, force=False):
        if self.refuses and not force:
            raise TimeoutError("element is not stable")
        self.box.value = self.text


class Items:
    def __init__(self, box, texts, refuses):
        self.list = [Item(box, t, refuses) for t in texts]

    def nth(self, j):
        return self.list[j]


def test_an_option_that_never_holds_still_is_clicked_anyway_and_checked(monkeypatch) -> None:
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    page, box = Page(), Box()
    items = Items(box, ["Facebook", "Job Board/Job Portal"], refuses=True)
    assert A._sr_choose(page, box, items, 1, "Job Board/Job Portal") is True
    assert box.value == "Job Board/Job Portal"


def test_a_pick_that_never_takes_closes_its_list(monkeypatch) -> None:
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    page = Page()

    class Stuck(Box):
        def fill(self, text):  # typing doesn't select either: the box stays empty
            pass

    box = Stuck()

    class Dead(Items):
        def nth(self, j):
            class X:
                def click(self, timeout=None, force=False):
                    raise TimeoutError("intercepts pointer events")
            return X()

    assert A._sr_choose(page, box, Dead(box, ["A"], True), 0, "A") is False
    assert page.keyboard.pressed[-1] == "Escape"  # never left open over the next fields
