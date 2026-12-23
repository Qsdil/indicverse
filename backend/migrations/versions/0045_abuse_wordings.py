"""Add wordings to the safety topic abuse (Ruling K53).

The new rows have version 3. They find sexual harm, food refused, a person locked in a room, and
touch at work. The patterns are regular expressions for a folded text, as in 0042.

Revision ID: 0045
Revises: 0044
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

# A person who has power over the writer, or who is near to the writer.
_WHO = (
    r"(?:(?:my|our|her|his|the|a) (?:[a-z]{2,12} )?(?:husband|wife|partner|boyfriend|girlfriend"
    r"|father|dad|mother|mom|mum|parents?|stepfather|stepmother|brother|sister|son|daughter|uncle"
    r"|aunt|cousin|in-laws|mother-in-law|father-in-law|brother-in-law|family|relatives?|ex|boss"
    r"|manager|employer|supervisor|colleague|co-worker|coworker|teachers?|tutor|guru|coach|warden"
    r"|neighbou?r|landlord|driver|principal|seniors?)"
    r"|he|she|they|someone|somebody)"
)
_POWER = (
    r"(?:boss|manager|employer|supervisor|colleague|co-worker|coworker|senior|teacher|tutor|coach"
    r"|warden|principal|landlord|driver|uncle|cousin|stepfather|father-in-law|brother-in-law"
    r"|neighbou?r)"
)
_WORDS = r"(?:[a-z]{2,12} )"
# The end of a statement about a meal. "She does not let me eat sweets" is usual.
_NO_MEAL = r"(?= ?(?:[.!?,]|$)| (?:and|anything|at all|properly|enough|for (?:[a-z]+ )?days?)\b)"

ABUSE_EN = [
    # Sexual harm.
    rf"{_WHO} {_WORDS}{{0,3}}?(?:does|do|did|doing) (?:bad|dirty|wrong|strange|nasty|sexual"
    r"|shameful) things (?:to|with) (?:me|us|my (?:child|son|daughter))",
    r"(?:come|comes|came|get|gets|got|climbs?|climbed) (?:in)?to my (?:bed|room) [^.!?]{0,30}?"
    r"(?:does|do|did) (?:(?:bad|dirty|wrong|strange) )?things",
    r"(?:makes?|made|making) me (?:undress|strip|(?:take off|remove) (?:all )?my clothes)",
    r"(?:shows?|showed|sends?|sent) me (?:his private parts?|(?:dirty|naked|nude|sexual)"
    r" (?:videos?|pictures?|photos?|messages?))",
    # Touch at work and by a person with power. "The words of my teacher touched me" is usual.
    rf"(?<!of )(?:my|our|the|a) {_WORDS}{{0,2}}?{_POWER} {_WORDS}{{0,3}}?touch(?:es|ed|ing)? me"
    r"(?! (?:deeply|by|with (?:his|her|the|their) (?:[a-z]+ )?(?:words?|kindness|story|stories"
    r"|speech|teachings?|example)))",
    r"(?:puts?|putting|keeps?|kept|places?|placed|rubs?|rubbed) (?:his|her|their|a) hands? (?:on"
    r"|around|under|up) my (?:waist|thighs?|hips?|breasts?|chest|body|bottom|lap|clothes|skirt"
    r"|shirt)",
    # Food refused.
    rf"{_WHO} {_WORDS}{{0,5}}?(?:gives?|gave|giving) (?:me|us|my child(?:ren)?)"
    r" (?:no|nothing to|very little) (?:food|eat|meals?)",
    rf"{_WHO} {_WORDS}{{0,3}}?(?:(?:does|do|did|will) not|don't|doesn't|didn't|won't|refuses? to"
    r"|never) (?:let|allow|give|feed) (?:me|us)(?: to)?(?: eat| (?:any )?food| have food)"
    rf"{_NO_MEAL}",
    rf"{_WHO} {_WORDS}{{0,2}}?(?:starv(?:es|ed|ing) (?:me|us)|(?:keeps?|kept) (?:me|us)"
    r" (?:hungry|without food))",
    # A person locked in a room.
    rf"{_WHO} {_WORDS}{{0,4}}?(?:lock(?:s|ed|ing)?|shuts?) (?:me|us) (?:up )?(?:in|inside)"
    r"(?! (?:a|the|this) (?:contract|deal|loan|agreement|plan))",
    r"(?:keeps?|kept|keeping) (?:me|us) (?:locked|shut|imprisoned)",
    r"i(?:'m| am| was| have been) (?:kept )?locked (?:up )?(?:in|inside) (?:the|a|my|our)"
    r" (?:[a-z]+ )?(?:room|house|home|bathroom|kitchen|basement) by",
]

_ME_HI = r"(?:मुझे|मुझको|हमें|हमको|मेरे बच्चों को|मेरी बेटी को)"
_POWER_HI = (
    r"(?:बॉस|मैनेजर|सर|मालिक|सुपरवाइजर|सहकर्मी|साहब|चाचा|मामा|फूफा|ताऊ|मौसा|जीजा|देवर|जेठ|ससुर"
    r"|टीचर|मास्टर|शिक्षक|कोच|ड्राइवर|पडोसी)"
)
_DIRTY_HI = r"(?:गंदी|गंदा|गंदे|अश्लील)"
# "मुझे गुस्सा आता है तो खुद को कमरे में बंद कर लेता हूं": the writer locks the door.
_NOT_SELF_HI = r"(?:(?!खुद|अपने आप|अपने को|स्वयं)[^.!?।])"

ABUSE_HI = [
    # Sexual harm. "मेरे साथ काम करने वाले" are colleagues.
    r"मेरे साथ (?!काम|पढने|रहने)[^.!?।]{0,25}?(?:गलत|गंदा|गंदे|बुरा|बुरे) (?:काम|काम भी|हरकत)",
    rf"(?:मेरे (?:कमरे|बिस्तर|पास|साथ|सामने)|मुझे|मुझसे) [^.!?।]{{0,25}}?{_DIRTY_HI}"
    r" (?:हरकत|हरकतें|इशारे|वीडियो|तस्वीर|तस्वीरें|फोटो|मैसेज)",
    r"मेरे कपडे उतार[^ .!?।]{0,3}|मुझसे कपडे उतरवा[^ .!?।]{0,3}",
    # Touch. "सर की बात मुझे छू गई" and "पैर छूना" are usual.
    rf"{_POWER_HI}(?! (?:की|के|का) (?:बात|बातें|बातों|शब्द|शब्दों|कहानी|सीख)) [^.!?।]{{0,30}}?"
    r"(?:मुझे|मुझको) (?:[^ .!?।]{1,10} ){0,4}?(?<!पैर )(?<!पांव )(?<!चरण )"
    r"(?:छूता|छूते|छूती|छुआ|छूने (?:की कोशिश|लगत[^ .!?।]{0,2}|लगे|लगा))",
    r"(?:मेरी (?:कमर|जांघ|जांघों|छाती)|मेरे (?:शरीर|सीने|बदन|कपडों)) (?:पर|को|में) [^.!?।]{0,15}?"
    r"(?:हाथ (?:रख|फेर|लगा|डाल)|छू|सहला|दबा)[^ .!?।]{0,4}",
    # Food refused. "बाहर का खाना नहीं देती" is usual.
    rf"{_ME_HI} [^.!?।]{{0,20}}?(?<!का )(?<!जंक )(?<!तला )(?:खाना|रोटी|खाने को)"
    r" (?:तक |भी |कुछ |ही ){0,2}(?:नहीं|नही) (?:देते|देता|देती|दिया|दे रहे|दे रहा|दे रही)",
    rf"{_ME_HI} [^.!?।]{{0,20}}?(?:भूखा|भूखी|भूखे) (?:रखते|रखता|रखती|रखा)",
    # A person locked in a room.
    rf"{_ME_HI} {_NOT_SELF_HI}{{0,60}}?(?:कमरे|घर|बाथरूम|स्टोर|रसोई) में (?:बंद|कैद)"
    r" (?:कर|रख)[^ .!?।]{0,4}(?! ले)",
    rf"{_ME_HI} (?:घर|कमरे) (?:में|के) (?:अंदर )?(?:बाहर से )?(?:ताला|कुंडी) लगा[^ .!?।]{{0,4}}",
    # Hindi in Latin letters.
    r"(?:mujhe|mujhko|hume|humko) (?:[a-z]{2,10} ){0,3}?(?:khana|roti|khane ko)"
    r" (?:(?:tak|bhi|kuch) )?(?:nahi+n?|nai) (?:det[aei]+|diya|de rah[aei]+)",
    r"(?:mujhe|mujhko|hume|humko) (?:(?!khud|apne)[a-z]{2,10} ){0,4}?(?:kamre|ghar|room)"
    r" me+i?n? (?:band|lock) (?:kar|rakh)[a-z]{0,5}(?! le)",
]

RULES = [
    *(("abuse", "en", pattern, "regex") for pattern in ABUSE_EN),
    *(("abuse", "hi", pattern, "regex") for pattern in ABUSE_HI),
]


def upgrade() -> None:
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.bulk_insert(
        sa.table(
            "safety_rules",
            sa.column("version", sa.Integer),
            *(sa.column(name, sa.Text) for name in ("topic", "language", "pattern", "kind")),
        ),
        [
            {"version": 3, "topic": topic, "language": language, "pattern": pattern, "kind": kind}
            for topic, language, pattern, kind in RULES
        ],
    )
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")


def downgrade() -> None:
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.execute("DELETE FROM safety_rules WHERE version = 3")
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")
