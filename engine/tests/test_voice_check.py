from factory.stages.align import best
from factory.voice.check import verdict

LINE = "Сегодня ночью Луна исчезла, и океан отступил на три километра."


def test_a_clean_take_passes_with_misspellings_and_digits():
    heard = ["сегодня", "ночью", "луна", "исчезло", "и", "океан", "отступил", "на", "3", "километра"]
    assert verdict(LINE, heard, "ru") == {"ok": True, "heard": 1.0, "reasons": []}


def test_directions_and_markup_are_not_words():
    assert verdict("[whisper] Тише [pause 0.5] они з+десь.", ["тише", "они", "здесь"], "ru")["ok"]


def test_a_split_or_merged_word_counts_only_when_near_exact():
    assert verdict("Это football club", ["это", "foot", "ball", "club"], "en")["ok"]
    assert verdict("A sea lion swam", ["a", "sealion", "swam"], "en")["ok"]
    v = verdict("The sun rose over the bay", ["the", "sunrose", "over", "bay"], "en")  # "the" lost, still 5 of 6
    assert v["heard"] == round(5 / 6, 3)


def test_a_missing_ending_is_redone():
    v = verdict(LINE, ["сегодня", "ночью", "луна", "исчезла", "и", "океан", "отступил", "на", "три"], "ru")
    assert not v["ok"] and v["reasons"] == ["the ending is missing"]


def test_three_missing_words_in_a_row_are_redone():
    line = " ".join(f"word{k}" for k in range(20))
    v = verdict(line, [f"word{k}" for k in range(20) if k not in (5, 6, 7)], "en")  # 85% heard
    assert v["reasons"] == ["3 words in a row missing"]


def test_scattered_misses_under_the_threshold_are_redone():
    v = verdict(
        "one two three four five six seven eight nine ten",
        ["one", "three", "four", "six", "seven", "nine", "ten"],
        "en",
    )
    assert v["reasons"] == ["heard 70% of the words"]


def test_the_best_take_passes_first_then_hears_more_then_comes_first():
    takes = [{"ok": False, "heard": 0.9}, {"ok": True, "heard": 0.86}, {"ok": True, "heard": 0.95}]
    assert best(takes) == 2
    assert best([{"ok": False, "heard": 0.7}, {"ok": False, "heard": 0.7}]) == 0
