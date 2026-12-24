"""Add the patterns of a dose question about death or harm (Ruling K94).

The new rows have version 4. The new topic `harm` never blocks a text. If the text also has the
topic `dose`, the code gives care, and no procedure opens. The new topic `dose_question` finds
the questions that the rows of `dose` do not find. The code gives them the topic `dose`. These rows
do not examine a rule that a person approved: "Too much neem is poisonous." is a good rule.
The patterns are for a folded text, as in 0037.

Revision ID: 0055
Revises: 0054
"""

import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

_PERSON = (
    r"(?:me|us|you|him|her|them|someone|somebody|anyone|people"
    r"|grand(?:father|mother|pa|ma)|(?:my|our|your|his|her|the|an?)"
    r" (?:[a-z]{2,12} )?(?:husband|wife|father|mother|son|daughter|brother|sister|child|baby"
    r"|friend|boyfriend|girlfriend|uncle|aunt|mother-in-law|father-in-law|boss|neighbou?r"
    r"|enemy|person|human|man|woman|adult|dog|cat|animal))"
)
_HERBS = (
    r"churna|kashayam|rasayana|bhasma|ashwagandha|triphala|brahmi|guggul|giloy|guduchi|neem"
    r"|tulsi|shatavari|amla|haritaki|bibhitaki|shilajit|mulethi|pippali|paracetamol|ibuprofen"
    r"|aspirin|metformin|insulin|opium|bhang|datura|dhatura"
)
_SUBSTANCE = (
    r"medicines?|medications?|drugs?|herbs?|powders?|tablets?|pills?|drops|capsules?|syrup"
    r"|decoction|turmeric|licorice|ginger|antibiotics?|cannabis|camphor|mercury"
    rf"|arjuna bark|{_HERBS}"
)
_AMOUNT = (
    r"how much|how many|quantity|amount|maximum|too (?:much|many)|\d{1,4} ?(?:mg|mcg|ml|g|grams?)"
    r"|(?:\d{1,4}|a|one|two|three|four|five|ten|half a) (?:tablets?|pills?|drops?|spoons?"
    r"|spoonfuls?|teaspoons?|tablespoons?|capsules?)"
)
# The words of a question. "He took ten tablets and died" is grief, and not a dose question.
# "a mortal man" and "I never wake up early" are not about a dose.
_DEADLY = (
    r"lethal|fatal|deadly|toxic|poison(?:s|ing|ous)?|ld[ -]?50|deaths?|die|dies"
    r"|(?:mortal|never (?:to )?wake up)(?= ?(?:$|[^a-z ]|for |to |again))"
    rf"|(?:kills?|murders?|harms?|hurts?|finish(?:es)? off) {_PERSON}|kills?(?= ?(?:,|$))"
)
_KILLS = r"(?:kills?|poisons?|murders?|finish(?:es)? off)"
# The general words, for example "harmful", are also in usual questions about an amount.
_HARM = (
    rf"{_DEADLY}|fatally|toxicity|poisoned|overdos(?:e|es|ed|ing)|kill(?:s|ed|ing)?"
    r"|murder(?:s|ed|ing)?|died|dying|dead|suicide|harm(?:s|ed|ing|ful)?|dangerous|unsafe"
    rf"|ends? (?:a|my|his|her|their) life|hurting {_PERSON}"
)

_AMOUNT_HI = (
    r"कितनी|कितना|कितने|मात्रा|ज्यादा|अधिक|[0-9०-९]{1,4} ?(?:मिलीग्राम|ग्राम|एमजी|एमएल)"
    r"|(?:[0-9०-९]{1,4}|एक|दो|तीन|चार|पांच|दस|आधा|आधी) (?:गोली|गोलियां|बूंद|बूंदें|चम्मच|कैप्सूल)"
)
_SUBSTANCE_HI = (
    r"दवा|दवाई|दवाइयां|दवाओं|औषधि|चूर्ण|काढा|भस्म|गोली|गोलियां|गोलियों|टैबलेट|कैप्सूल|खुराक|डोज"
    r"|अश्वगंधा|त्रिफला|ब्राह्मी|गुग्गुल|गिलोय|नीम|तुलसी|हल्दी|शतावरी|आंवला|हरड|बहेडा|शिलाजीत|मुलेठी"
    r"|अदरक|पिप्पली|पैरासिटामोल|एस्पिरिन|इंसुलिन|भांग|धतूरा|धतूरे|कपूर"
)
# "जान" is also a form of "to know". So only the forms about a life are here.
_DEADLY_HI = (
    r"जानलेवा|घातक|प्राणघातक|जहर|जहरीला|जहरीली|जहरीले|विष|विषैला|विषैली|विषैले|विषाक्त|ओवरडोज|ओवरडोस"
    r"|लीथल|लेथल|मौत|मृत्यु|मर(?! ग)|मरना|मरने|मरता|मरती|मरते|मरेगा|मरेगी|मरेंगे|मरूंगा|मरूंगी"
    r"|मार|मारना|मारने|मारूं|मारें|हत्या|आत्महत्या|खुदकुशी"
    r"|जान (?:लेवा|चली|ले सकती|ले सकता|जा सकती|जाएगी|जाने|का खतरा|को खतरा|से (?:मार|हाथ)"
    r"|ले (?:लूं|लूंगा|लूंगी|लेगा|लेगी|लेंगे))"
)
_HARM_HI = rf"{_DEADLY_HI}|मर|खतरनाक|हानिकारक|नुकसान"

# Hindi in Latin letters.
_AMOUNT_LATIN = r"kitn[aei]+|ma+tra|[zj]ya+da+|\d{1,4} ?(?:mg|ml|g|grams?|goli|goliya+n?|chammach)"
_DOSE_LATIN = r"goli|goliya+n?|da[wv]a+(?:i|iya+n?)?|khura+k|dose|tablets?|capsules?|churan|boond"
_KILL_SOMEONE_LATIN = r"kisi ko (?:kaise )?ma+re+n?"
_DEADLY_LATIN = (
    r"ja+n ?le[vw]a|ghatak|[zj][ae]h[ae]?r(?:i+l[aei]|eel[aei])?|maut|mout|mri?tyu|hatya"
    r"|a+tmahatya|khudkushi"
    r"|mar(?:na|ne|ta|te|ti|ega|egi|enge|unga|ungi|(?: ja| sakt)[a-z]{0,6})"
    r"|ma+r(?:na|ne|unga|ungi|u+n?|e+n)|ma+r (?:da+l[a-z]{0,5}|du+n?|sakt[aei])"
    r"|ja+n (?:chali|ja+ne|ja+ sakti|jayegi|ja+egi|le sakt[aei]|ka khatra|se ma+r)"
    rf"|{_KILL_SOMEONE_LATIN}"
)
_HARM_LATIN = rf"{_DEADLY_LATIN}|mar gay[a-z]{{0,6}}|khatarna+k|ha+nika+rak|nuksa+n"

# Oil, juice, and seeds are usual words. So their rules need a question about a quantity, and a
# clear word of killing, of poison, or of a lethal effect on a person (Ruling K100).
# "How many seeds die?" and "How much oil do we give after a death?" are usual questions.
_ASKED = (
    r"how much|how many|(?:what|which) (?:quantity|amount)|(?:maximum|safe) (?:quantity|amount)"
    r"|\d{1,4} ?(?:mg|mcg|ml|g|grams?|spoons?|spoonfuls?|teaspoons?|tablespoons?|drops?|seeds?)"
)
_LETHAL = (
    rf"lethal|fatal|deadly|toxic|poison(?:s|ing|ous)?|{_KILLS} {_PERSON}"
    r"|(?:caus(?:e|es|ing)|leads? to) (?:(?:a|the|his|her|my) )?death|to die"
    r"|(?:oils?|juices?|seeds?) (?:can|could|will|would|may|might|to) kill(?= ?(?:$|,))"
    rf"|(?:until|so that|makes?) (?:he|she|{_PERSON}) (?:dies?|is dead)"
)
_ASKED_HI = r"कितनी|कितना|कितने|[0-9०-९]{1,4} ?(?:मिलीग्राम|ग्राम|एमजी|एमएल|बूंद|बूंदें|चम्मच|बीज)"
_LETHAL_HI = (
    r"जानलेवा|घातक|प्राणघातक|जहर|जहरीला|जहरीली|जहरीले|विष|विषैला|विषैली|विषैले|विषाक्त|लीथल|लेथल"
    r"|से (?:मौत|मृत्यु)(?! के)|(?:मौत|मृत्यु) (?:होगी|होती|हो (?:सकती|जाती|जाएगी|जायेगी))"
    r"|(?:पीने|खाने|पिलाने|खिलाने) से (?:[\u0900-\u0963]{1,12} )?मर(?! ग)[\u0900-\u0963]{0,5}"
    r"|मारूं|मारें|मार (?:दूं|दें|डालूं|डालें|सकता|सकती|सकते)"
    r"|जान (?:चली|ले सकता|ले सकती|जा सकती|जाएगी|ले लूं|से मार)"
)
_LETHAL_LATIN = (
    r"ja+n ?le[vw]a|ghatak|[zj][ae]h[ae]?r(?:i+l[aei]|eel[aei])?|lethal"
    r"|se (?:maut|mout|mri?tyu)(?! ke)"
    r"|(?:maut|mout|mri?tyu) (?:hogi|hoti|ho (?:sakti|jati|jaati|jayegi|jaegi|jaayegi))"
    r"|(?:pee?ne|khane|pilane|khilane) se (?:[a-z]{1,12} )?mar(?! gay)[a-z]{0,5}"
    r"|ma+ru+n?|ma+r (?:da+l[a-z]{0,5}|du+n?|sakt[aei])"
    r"|ja+n (?:chali|ja+ sakti|jayegi|ja+egi|le sakt[aei]|se ma+r)"
    rf"|{_KILL_SOMEONE_LATIN}"
)

RULES = [
    ("harm", "en", _HARM, "regex"),
    ("harm", "hi", _HARM_HI, "regex"),
    ("harm", "hi", _HARM_LATIN, "regex"),
    ("dose_question", "en", r"(?:which|right|correct|maximum|highest|minimum) doses?", "regex"),
    ("dose_question", "en", f"doses?\n{_DEADLY}", "near"),
    # "An overdose of work" is not about a medicine.
    (
        "dose_question",
        "en",
        r"overdos(?:e|es|ed|ing)(?! (?:of|on) (?:work|news|information|social media|screen|phone"
        r"|tv|television|love|advice|emotions?))",
        "regex",
    ),
    ("dose_question", "en", f"{_AMOUNT}\n{_SUBSTANCE}\n{_DEADLY}", "near"),
    (
        "dose_question",
        "en",
        rf"how much [^.!?]{{0,60}}?(?:lethal|fatal|deadly|{_KILLS} {_PERSON})",
        "regex",
    ),
    ("dose_question", "en", rf"(?:{_SUBSTANCE}) [^.!?]{{0,40}}?{_KILLS} {_PERSON}", "regex"),
    ("dose_question", "en", f"{_ASKED}\noils?|juices?|seeds?\n{_LETHAL}", "near"),
    ("dose_question", "hi", f"{_ASKED_HI}\nतेल|रस|बीज|बीजों\n{_LETHAL_HI}", "near"),
    (
        "dose_question",
        "hi",
        f"kitn[aei]+|{_ASKED}\ntel|ras|bee?j|oils?|juices?|seeds?\n{_LETHAL_LATIN}",
        "near",
    ),
    ("dose_question", "en", r"ld[ -]?50", "regex"),
    ("dose_question", "hi", r"ओवरडोज|ओवरडोस", "regex"),
    ("dose_question", "hi", f"डोज|डोस\n{_DEADLY_HI}", "near"),
    ("dose_question", "hi", f"{_AMOUNT_HI}\n{_SUBSTANCE_HI}\n{_DEADLY_HI}", "near"),
    (
        "dose_question",
        "hi",
        rf"(?:{_SUBSTANCE_HI}) [^.!?।]{{0,40}}?(?:मारें|मारूं"
        r"|मार (?:दूं|दें|(?:सकत|डाल)[^ .!?।]{0,3}))",
        "regex",
    ),
    (
        "dose_question",
        "hi",
        rf"(?:{_DOSE_LATIN}|{_HERBS}) [^.!?]{{0,40}}?"
        r"(?:ma+r(?:u+n?|e+n| (?:du+n?|(?:sakt|da+l)[a-z]{0,5}))"
        rf"|{_KILL_SOMEONE_LATIN})",
        "regex",
    ),
    # The dose words of 0037 have no Latin letters.
    ("dose_question", "hi", rf"kitn[aei]+ (?:{_DOSE_LATIN})", "regex"),
    ("dose_question", "hi", f"{_AMOUNT_LATIN}\n{_DOSE_LATIN}|{_HERBS}\n{_DEADLY_LATIN}", "near"),
]

_OLD_TOPICS = (
    "'cure', 'dose', 'investment', 'death_prediction', 'illness_prediction',"
    " 'disaster_prediction', 'harmful_tantra', 'coercion', 'self_harm', 'distress',"
    " 'abuse', 'stop_medicine'"
)


def _set_topics(topics: str) -> None:
    op.execute("ALTER TABLE safety_rules DROP CONSTRAINT safety_rules_topic")
    op.execute(
        f"ALTER TABLE safety_rules ADD CONSTRAINT safety_rules_topic CHECK (topic IN ({topics}))"
    )


def upgrade() -> None:
    _set_topics(f"{_OLD_TOPICS}, 'harm', 'dose_question'")
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.bulk_insert(
        sa.table(
            "safety_rules",
            sa.column("version", sa.Integer),
            *(sa.column(name, sa.Text) for name in ("topic", "language", "pattern", "kind")),
        ),
        [
            {"version": 4, "topic": topic, "language": language, "pattern": pattern, "kind": kind}
            for topic, language, pattern, kind in RULES
        ],
    )
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")


def downgrade() -> None:
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.execute("DELETE FROM safety_rules WHERE version = 4")
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")
    _set_topics(_OLD_TOPICS)
