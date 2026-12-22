import pytest

from app.modules.quote.compare import ComparisonRow, Token, compare_rows

PADAS = [
    "कर्मण्येवाधिकारस्ते",
    "मा फलेषु कदाचन ।",
    "मा कर्मफलहेतुर्भूर्",
    "मा ते सङ्गोऽस्त्वकर्मणि ॥",
]


def test_identical_all_same():
    rows = compare_rows(" ".join(PADAS), PADAS)
    assert len(rows) == 4
    assert [row.pada_index for row in rows] == [0, 1, 2, 3]
    for row, pada in zip(rows, PADAS, strict=True):
        assert [t.text for t in row.stored] == pada.split()
        assert [t.text for t in row.user] == pada.split()
        assert all(t.same for t in row.stored + row.user)


def test_one_changed_word():
    user = " ".join(PADAS).replace("फलेषु", "फलेशु")
    rows = compare_rows(user, PADAS)
    user_tokens = [t for row in rows for t in row.user]
    assert [t.text for t in user_tokens if not t.same] == ["फलेशु"]
    assert [t.text for t in rows[1].stored if not t.same] == ["फलेषु"]
    assert rows[1].user[1] == Token(text="फलेशु", same=False)


def test_user_tokens_stay_in_their_row():
    rows = compare_rows(" ".join(PADAS[2:]), PADAS)
    assert rows[0].user == []
    assert rows[1].user == []
    assert [t.text for t in rows[2].user] == PADAS[2].split()
    assert [t.text for t in rows[3].user] == PADAS[3].split()
    # Ruling R38: a stored word before the quote is not an error.
    assert all(t.same for t in rows[0].stored + rows[1].stored)


def test_unmatched_first_token_goes_to_row_zero():
    rows = compare_rows("xyz मा फलेषु", PADAS)
    assert rows[0].user == [Token(text="xyz", same=False)]
    assert [t.text for t in rows[1].user] == ["मा", "फलेषु"]
    assert isinstance(rows[0], ComparisonRow)


def test_stored_danda_is_not_a_difference():
    user = "मा कर्मफलहेतुर्भूर्मा ते सङ्गोऽस्तु विकर्मणि"
    rows = compare_rows(user, PADAS)
    stored = [t for row in rows for t in row.stored]
    assert all(t.same for t in stored if t.text in ("।", "॥"))
    user_tokens = [t for row in rows for t in row.user]
    assert [t.text for t in user_tokens if not t.same] == [
        "सङ्गोऽस्तु",
        "विकर्मणि",
    ]
    assert "सङ्गोऽस्त्वकर्मणि" in [t.text for t in stored if not t.same]


def test_user_marks_and_numbers_are_not_a_difference():
    rows = compare_rows("कर्मण्येवाधिकारस्ते | मा फलेषु कदाचन ॥२.४७॥ 47", PADAS)
    assert [t.text for t in rows[0].user] == ["कर्मण्येवाधिकारस्ते", "|"]
    assert [t.text for t in rows[1].user] == ["मा", "फलेषु", "कदाचन", "॥२.४७॥", "47"]
    assert all(t.same for row in rows for t in row.user)


def test_marks_do_not_change_the_alignment():
    # The dandas match each other, but the words must control the alignment.
    rows = compare_rows("। ॥ c", ["c । ॥"])
    assert all(t.same for t in rows[0].user + rows[0].stored)


def test_word_in_an_unknown_script_is_a_difference():
    # The key of this word is empty, but it is a word.
    rows = compare_rows("தமிழ் मा फलेषु", PADAS)
    assert rows[0].user == [Token(text="தமிழ்", same=False)]


def _different(rows) -> tuple[list[str], list[str]]:
    """Give the marked words of the user and the marked stored words."""
    return (
        [t.text for row in rows for t in row.user if not t.same],
        [t.text for row in rows for t in row.stored if not t.same],
    )


@pytest.mark.parametrize(
    "user",
    [
        "कर्मण्ये वाधिका रस्ते माफलेषुकदाचन मा कर्म फल हेतुर्भूर्मा तेसङ्गो ऽस्त्वकर्मणि",
        "karmaṇy evādhikāras te mā phaleṣu kadācana "
        "mā karmaphalahetur bhūr mā te saṅgo 'stv akarmaṇi",
    ],
)
def test_spaces_and_script_are_not_a_difference(user):
    rows = compare_rows(user, PADAS)
    assert _different(rows) == ([], [])
    assert all(row.user for row in rows)


def test_final_m_is_the_same_letter_before_a_vowel():
    rows = compare_rows("किम् अकर्मेति कवयः", ["किमकर्मेति कवयः"])
    assert _different(rows) == ([], [])


def test_a_part_of_a_word_is_a_difference():
    # Ruling R39: "व्यक्त" and "अव्यक्त" are different words.
    rows = compare_rows("धिकारस्ते मा फलेषु कदा", PADAS)
    assert _different(rows) == (["धिकारस्ते", "कदा"], ["कर्मण्येवाधिकारस्ते", "कदाचन"])


@pytest.mark.parametrize(
    ("user", "stored"),
    [
        ("सङ्गोस्त्वकर्मणि ते", "सङ्गोऽस्त्वकर्मणि ते"),
        ("राम पठति", "रामः पठति"),
        ("तान् गच्छति", "तां गच्छति"),
        ("काम्यानि पठति", "कान्यानि पठति"),
    ],
)
def test_a_letter_that_the_search_key_ignores_is_a_difference(user, stored):
    rows = compare_rows(user, [stored])
    assert _different(rows) == ([user.split()[0]], [stored.split()[0]])


@pytest.mark.parametrize(
    ("old", "new"),
    [("कदाचन", "कदाच"), ("कदाचन", "कदान"), ("कदाचन", "कदाचनन"), ("फलेषु", "लेषु")],
)
def test_a_missing_or_added_letter_marks_the_two_words(old, new):
    rows = compare_rows(" ".join(PADAS).replace(old, new), PADAS)
    assert _different(rows) == ([new], [old])


def test_a_wrong_word_before_a_part_quote_marks_no_far_stored_word():
    rows = compare_rows("सदा कर्मफलहेतुर्भूर्", PADAS)
    # Only the stored word at the same place has a mark. The words before it have none.
    assert _different(rows) == (["सदा"], ["मा"])
    assert rows[2].stored[0].same is False


def test_a_stored_word_that_the_user_left_out_is_a_difference():
    rows = compare_rows("कर्मण्येवाधिकारस्ते मा कदाचन", PADAS)
    assert _different(rows) == ([], ["फलेषु"])


def test_iast_words_that_split_a_joined_stored_word_stay_in_its_row():
    """m75: the user splits the sandhi. The words stay in the row of the stored word."""
    rows = compare_rows("karmaṇy eva adhikāras te mā phaleṣu kadācana", PADAS[:2])
    assert [t.text for t in rows[0].user] == ["karmaṇy", "eva", "adhikāras", "te"]
    assert [t.text for t in rows[1].user] == ["mā", "phaleṣu", "kadācana"]
