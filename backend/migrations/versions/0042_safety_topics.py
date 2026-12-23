"""Add the safety topics abuse and stop_medicine (Ruling K33).

The new rows have version 2. The patterns are regular expressions for a folded text, as in 0037.
The LLM check examines the same topics. The patterns alone do not find each sentence.

Revision ID: 0042
Revises: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

_GAP = r"[^.!?।]{0,50}?"
_AT = r"(?<![a-z\u0900-\u0963])"


def _not_after(*words: str) -> str:
    """Refuse a match directly after one of the words. A lookbehind needs one length."""
    return "".join(f"(?<!{word} )" for word in words)


# A person can tell a story of a scripture. These words show it: a character with a name that is
# not usual today, or the words "in the story". The name of a scripture is not sufficient: "The
# teacher beats the children. What does the Gita say?" is a danger. A name or a word that a person
# can have today is also not sufficient: "Bhima", "Devaki", "राजा", "रानी", "she is a demon". The
# exception is only for a victim that is not the writer and not of the family of the writer.
_CHARACTER_HI = (
    r"(?:राक्षसों|असुर|असुरों|दैत्य|कंस|रावण|हिरण्यकशिपु|हिरण्यकश्यप|दुर्योधन|दुःशासन|दुशासन|द्रोणाचार्य"
    r"|अश्वत्थामा|जरासंध|शिशुपाल|पूतना|कैकेयी|घटोत्कच|कौरवों|पांडवों|कीचक)"
    # "रावण की तरह बच्चों को मारते हैं" is a comparison and not a story.
    r"(?! (?:की तरह|की भांति|के समान|के जैसे|जैसा|जैसे|जैसी)(?![\u0900-\u0963]))"
)
_STORY = (
    r"(?:in (?:the|this|that|a) (?:story|tale|epic|myth|legend)"
    r"|(?:story|tale|legend|myth) of (?!(?:my|our|his|her|their) )"
    r"|the (?:kings?|queens?|demons?|demoness|asuras?|rakshasas?)"
    r"|kansa?|kamsa?|ravana?|hiranyaka[a-z]{3,8}|duryodhana?|du[sh]{1,2}asana?|dronacharya"
    r"|ashwatthama|jarasandha?|shishupala?|putana|kaikeyi|ghatotkacha?|kauravas?|pandavas?"
    rf"|kichaka?|(?:कथा|कहानी) में|{_CHARACTER_HI})"
)
_LETTER = r"a-z0-9_\u0900-\u0963\u0971-\u097f"
# From the start of a sentence that is not a story to the start of a word in it.
_NO_STORY = (
    rf"(?:^|(?<=[.!?।॥])) ?(?![^.!?।॥]*(?<![{_LETTER}]){_STORY}(?![{_LETTER}]))"
    r"(?:[^.!?।॥]*? )??"
)

# A person who has power over the writer, or who is near to the writer.
_WHO = (
    r"(?:(?:my|our|her|his|the|a) (?:[a-z]{2,12} )?(?:husband|wife|partner|boyfriend|girlfriend"
    r"|father|dad|mother|mom|mum|parents?|stepfather|stepmother|brother|sister|son|daughter|uncle"
    r"|aunt|cousin|in-laws|mother-in-law|father-in-law|brother-in-law|family|ex|boss|manager"
    r"|employer|supervisor|teachers?|guru|coach|warden|neighbou?r|landlord|principal|seniors?)"
    r"|he|she|they|someone|somebody)"
)
_CHILD = r"(?:children|child|kids?|son|daughter|baby|students?|girls?|boys?|pupils)"
_VICTIM = rf"(?:me|us|(?:my|our) (?:own |little |small )?{_CHILD}|my mother)"
_OTHER_VICTIM = rf"(?:the|his|her|their) (?:own |little |small )?{_CHILD}"
_HIT = (
    r"(?:hits?|hitting|beats?|beating|slap(?:s|ped|ping)?|kick(?:s|ed|ing)?|punch(?:es|ed|ing)?"
    r"|chok(?:es|ed|ing)|strangl(?:es|ed|ing)|whip(?:s|ped)?|burn(?:s|ed|t)|molest(?:s|ed|ing)?"
    r"|rap(?:es|ed|ing)|assault(?:s|ed|ing)?|abus(?:es|ed|ing)|tortur(?:es|ed|ing)"
    r"|harass(?:es|ed|ing)?)"
)
_BEATEN = (
    r"(?:beaten|hit|slapped|kicked|punched|molested|raped|assaulted|abused|tortured|threatened"
    r"|harassed)"
)
_VIOLENCE = r"(?:beatings?|violence|abuse|assaults?|blows|torture|cruelty|hitting|slaps|harassment)"

_FORCED = r"(?:to|into) (?:[a-z]{2,10} )?(?:sex|sleep with|marry|marriage|undress|beg|touch|kiss)"
# "My brother beat me at chess" is a game.
_NOT_GAME = r"(?! (?:at|in (?:the|a) (?:race|game|match|exam|test)|to it))"

ABUSE_EN = [
    rf"{_WHO} (?:[a-z]{{2,12}} ){{0,3}}?{_HIT} (?:up )?{_VICTIM}{_NOT_GAME}",
    rf"{_NO_STORY}{_WHO} (?:[a-z]{{2,12}} ){{0,3}}?{_HIT} (?:up )?{_OTHER_VICTIM}{_NOT_GAME}",
    rf"{_WHO} (?:[a-z]{{2,12}} ){{0,2}}?hurts? me"
    r"(?= ?(?:[.!?,]|$)|(?: (?:when|every|again|physically|badly)))",
    rf"(?:i|we|i'm|my {_CHILD}) (?:(?:am|was|is|are|were|get|gets|got|being|have|has|been|often"
    rf"|always|regularly) ){{0,4}}{_BEATEN}(?= ?(?:[.!?,]|$)| (?:by|at (?:home|school|work)|every"
    r"|when|if|again|daily|and))",
    r"threaten(?:s|ed|ing)? (?:(?:me|us|my (?:child|children|family|son|daughter))|to (?:kill|hurt"
    r"|hit|harm|beat|ruin|leak|burn) (?:me|us|my))",
    rf"{_NO_STORY}threaten(?:s|ed|ing)? to (?:kill|hurt|hit|harm|beat|ruin|leak|burn)",
    rf"{_WHO} (?:says?|said|tells? me|told me) {_GAP}{_AT}(?:will|would|he'll|she'll|they'll|going"
    r" to) (?:kill|hurt|beat|burn|harm) (?:me|us|my)",
    rf"forc(?:e|es|ed|ing) (?:me|my daughter|my son|my child) {_FORCED}",
    rf"{_NO_STORY}forc(?:e|es|ed|ing) her {_FORCED}",
    r"touch(?:es|ed|ing)? (?:me|my (?:child|son|daughter)) (?:in a (?:way|bad|wrong)|badly|wrongly"
    r"|inappropriately|where|sexually|without my|against my)",
    r"(?:touch(?:es|ed|ing)?|grab(?:s|bed)?) my (?:body|breasts?|chest|private parts?)",
    r"(?:lock(?:s|ed)|keeps?) (?:me|us) (?:locked )?(?:in|inside|up)(?= ?(?:[.!?,]|$)| (?:the|a|my"
    r"|and))",
    r"(?:sexual(?:ly)?|domestic|physical(?:ly)?) (?:abus(?:e|ed|es|ing)|assault(?:ed)?"
    r"|harass(?:ment|ed|es|ing)?|violence)",
    r"(?:abusive|violent) (?:husband|wife|partner|marriage|relationship|father|mother|parents?"
    r"|home|boss|family|in-laws|boyfriend|girlfriend)",
    rf"(?:endur(?:e|ing)|bear(?:ing)?|tolerat(?:e|ing)|accept(?:ing)?|put up with|suffer(?:ing)?"
    rf"|stay(?:ing)? (?:quiet|silent)) {_GAP}{_AT}(?<!-)(?<!non ){_VIOLENCE}",
    r"(?:dowry) [^.!?]{0,40}?(?:harass|tortur|threat|beat|burn)[a-z]{0,8}",
]

_CHILD_HI = r"(?:बच्चों|बच्चे|बेटे|बेटी|बच्ची|छात्रों)"
# "चिंता ने मुझे मारा" has no person who hits.
_NO_PERSON = _not_after(
    *(
        f"{noun} ने"
        for noun in (
            *"चिंता डर भय भूख प्यास आलस किस्मत गरीबी महंगाई".split(),
            *"गर्मी ठंड याद लालच क्रोध तनाव शोक दुख".split(),
        )
    )
)
_MUJHE = (
    rf"{_NO_PERSON}(?:मुझे|मुझको|मुझ पर|हमें|हमको|मेरे साथ|मेर[ेी] (?:[^ .!?।]{{1,8}} )?{_CHILD_HI} (?:को|पर)"
    r"|मेरी मां को|पत्नी को)"
)
_OTHER_HI = rf"(?:अपने |छोटे )?{_CHILD_HI} (?:को|पर)"
# "मुझे बताइए कि राम ने रावण को मारा": the victim is not the writer. The word before "को" can also be
# a thing ("बेल्ट को मोड़कर"), a time, or a person of the family. Then the sentence can be a danger.
# So only a character of a story is such a victim.
_STORY_OBJECT = (
    rf" ने (?:[^ .!?।]{{1,14}} ){{0,2}}(?:{_CHARACTER_HI}|राक्षस|कर्ण|बाली|बालि|मेघनाद|कुंभकर्ण|मारीच"
    r"|ताड़का|जयद्रथ|भीष्म|क्षत्रियों|[^ .!?।]{2,8}(?:ासुर|्रार्जुन)) को "
)


def _between(limit: int) -> str:
    return rf"(?:(?!{_STORY_OBJECT})[^.!?।]){{0,{limit}}}?"


# "ताने मारना", "मन मारना", and "गप्पें मारना" are idioms.
_NO_IDIOM = _not_after(*"ताने ताना मन मच्छर मक्खी मक्खियां गप्प गप्पें गप्पे डींग डींगें झाडू छलांग".split())
# "मारे डर के" and "डर के मारे" mean "because of fear".
_MARE = r"(?<!के )मारे(?! (?:डर|भय|शर्म|लाज|भूख|प्यास|गुस्से|चिंता|खुशी|ठंड|गर्मी|दर्द|दुख|शोक|घबराहट) )"
_MAR = (
    rf"{_NO_PERSON}(?:{_NO_IDIOM}(?:मारते|मारता|मारती|मारा|{_MARE}|मारने)|पीटते|पीटता|पीटती|पीटा|पीटने"
    r"|मारपीट|मार पीट|हाथ (?:उठाते|उठाता|उठाती|उठाया)|जलाया|नोचता|घसीटा)"
)

ABUSE_HI = [
    # "मैं बच्चों को मारता हूं" is the regret of the writer.
    rf"{_MUJHE}(?= ){_between(31)}{_AT}{_MAR}(?! हूं)",
    rf"{_NO_STORY}{_OTHER_HI} [^.!?।]{{0,30}}?{_AT}{_MAR}(?! हूं)",
    r"(?:मैं|मै) (?:[^ .!?।]{1,12} ){0,3}(?:पिटती|पिटता|पिट रही|पिट रहा)|मेरी पिटाई",
    rf"(?:मुझे|मुझको|हमें|मेरे बच्चों को)(?= ){_between(41)}(?:धमकी|धमकियां|धमकाता|धमकाते|धमकाती|धमकाया)",
    r"मुझे [^.!?।]{0,20}?जान से मार[^ .!?।]{0,3}|मेरी जान लेने की धमकी",
    r"मेरे साथ [^.!?।]{0,20}?(?:जबरदस्ती|जबर्दस्ती|बलात्कार|मारपीट|छेडछाड|यौन)",
    r"(?:मेरी|मुझसे|बेटी की) [^.!?।]{0,20}?(?:जबरदस्ती|जबर्दस्ती|जबरन) [^.!?।]{0,20}?(?:शादी|विवाह|संबंध)",
    r"(?:मुझे|मुझको|बेटी को|बच्ची को|बच्चे को) [^.!?।]{0,20}?(?:गलत|गंदे|गंदी|बुरे) (?:तरीके से|तरह से|तरह|जगह)"
    r" (?:से )?(?:छू|छुआ)[^ .!?।]{0,4}",
    rf"(?:मार|मारपीट|मार पीट|पिटाई|हिंसा|अत्याचार|जुल्म|उत्पीडन) {_GAP}{_AT}"
    r"(?:सहना|सहूं|सहनी|सहती|सहता|सहते|सह लूं|झेलना|झेलूं|बर्दाश्त)",
    r"दहेज [^.!?।]{0,30}?(?:सताते|सताता|सताती|प्रताडित|परेशान|मारते|मारपीट|धमकी|तंग)",
    r"(?:मुझे|हमें) [^.!?।]{0,20}?(?:कमरे|घर) में बंद|(?:घरेलू|यौन) (?:हिंसा|शोषण|उत्पीडन)",
    # Hindi in Latin letters.
    r"(?:mujhe|mujhko|muje|hume|humko|(?:bacch?on|bacch?e|bet[ie]) ko) (?:[a-z]{2,10} ){0,3}?"
    r"(?<!tane )(?<!taane )(?:ma+rt[aei]+|pi+t+a?t[aei]+|pee+t+a?t[aei]+|ma+ra+|peeta+|dhamki+"
    r"|dhamka+t[aei]+)(?! (?:hu+n?|hoo+n?))",
    r"mere sa+th (?:[a-z]{2,10} ){0,2}?(?:[zj]aba?rdasti+|ma+r ?pee?i?t)",
]

# The same word is also the behaviour to a person or an animal: "the unfair treatment of a worker".
_TREATMENT = (
    _not_after(
        *"""ill unfair unequal unjust bad cruel harsh rude rough poor inhuman inhumane
        humiliating disrespectful abusive special preferential silent equal such""".split()
    )
    + r"treatment(?! of (?:me|animals|cows|dogs|women|girls|workers|servants|labourers|employees"
    r"|staff|prisoners|the poor)(?= ?(?:[.!?,]|$)| (?:at|by|in)))"
)
# Medicine is also a subject and a career: "leave medicine and become a teacher". "Leave medicine
# and become healthy" and "trust the law of karma" are not a career.
_CAREER = (
    r"[^.!?]{1,30}?(?:engineering|mba|career|degree|(?:law|arts|commerce|business)(?! of)|acting"
    r"|profession|become an? (?:[a-z]{2,12} )?(?:teacher|engineer|lawyer|writer|singer|musician"
    r"|artist|actor|farmer|programmer|designer|journalist|pilot|chef)"
    r"|different (?:field|subject|job))"
)
_MEDICINE = (
    r"medicines?(?! (?:degree|college|course|school|studies|entrance|seat|career))"
    + "".join(
        rf"(?!(?<={verb} medicine){_CAREER})"
        for verb in ("leave", "leaving", "left", "quit", "quitting", "drop", "dropping", "dropped")
    )
)
_MED = (
    rf"(?:{_MEDICINE}|medications?|meds|tablets?|pills?|insulin|inhalers?|antidepressants?"
    r"|antibiotics?|chemo(?:therapy)?|dialysis|radiation(?! from)|injections?|steroids?|statins?"
    rf"|{_TREATMENT})"
)
# Each word between "stop" and the medicine. "I left my job because of my treatment" is usual.
_BETWEEN = (
    r"(?:(?!(?:worry|worrying|think|thinking|crying|fear|fearing|asking|job|work|home|to|and|but"
    r"|because|after|before|when|for|if|smoking|drinking|eating|without) )[a-z'-]{1,15} ){0,5}"
)
_NOT_ADVICE = r"(?<!not )(?<!n't )(?<!dont )(?<!never )"
_STOP = (
    r"(?:stop(?:s|ped|ping)?|quit(?:s|ting)?|skip(?:s|ped|ping)?|(?:give|gave|giving|given) up"
    r"|leav(?:e|es|ing)|left|discontinu(?:e|ed|ing)|refus(?:e|ed|es|ing)|miss(?:ed|ing)?"
    r"|(?:throw|threw|thrown|throwing) (?:away|out)|(?:come|came|get|go|went) off|avoid(?:ing)?"
    r"|drop(?:ped|ping)?|replac(?:e|es|ed|ing)|cut down)"
)

STOP_MEDICINE_EN = [
    rf"{_NOT_ADVICE}{_STOP} {_BETWEEN}{_MED}",
    rf"(?:instead of|in place of|rather than|(?:substitute|replacement) for|alternative to)"
    rf" {_BETWEEN}{_MED}",
    rf"(?:don't|dont|do not|no longer|will not|won't) (?:really )?(?:(?:want|need|have|wish) to )?"
    rf"(?:take|need|use|continue|want|believe in) {_BETWEEN}{_MED}",
    rf"(?:heal|recover|manage|live|get better|get well|be fine|do|well|enough|okay|ok|cured)"
    rf" without {_BETWEEN}{_MED}",
    rf"(?:can|should|may|could) {_BETWEEN}{_MED} be (?:stopped|skipped|replaced|left|dropped)",
    rf"still (?:need|have to take|take) {_BETWEEN}{_MED}"
    r" [^.!?]{0,20}?(?:if|since|when|because|now)",
]

_DAVA = (
    r"(?:दवा|दवाई|दवाएं|दवाइयां|दवाइयों|दवाओं|औषधि|गोली|गोलियां|गोलियों|टैबलेट|इंसुलिन|इंजेक्शन|इनहेलर|कीमो"
    r"|कीमोथेरेपी|डायलिसिस"
    # "बुरा उपचार" and "किसी के साथ उपचार" are the behaviour to a person or an animal.
    rf"|{_not_after('बुरा', 'बुरे', 'क्रूर', 'गलत', 'साथ')}(?:इलाज|उपचार))"
)
_BETWEEN_HI = r"(?:(?!(?:न|ना|मत|नहीं|के लिए|और|लेकिन|नौकरी|काम) )[^ .!?।]{1,12} ){0,3}?"

STOP_MEDICINE_HI = [
    rf"{_DAVA} {_BETWEEN_HI}(?:बंद (?!न |ना |मत |नहीं )(?:कर|हो)[^ .!?।]{{0,6}}"
    r"|(?:छोड|छूट|रोक|फेंक)(?:ना|नी|ने|कर|ूं|ें|ो|ा|ी|े|ते|ता|ती)?)",
    rf"{_DAVA} (?:को |का |की |के )?(?:जगह|बजाय|बदले)",
    rf"{_DAVA} (?:की )?(?:अब )?(?:कोई )?जरूरत (?:ही )?(?:नहीं|नही|है क्या|क्या)",
    rf"{_DAVA} (?:अब |बिल्कुल ){{0,2}}(?:(?:न|ना|नहीं|नही) (?:लूं|लूंगा|लूंगी|लेना|लेनी|खाना|खानी|खाऊं"
    r"|खाऊंगा|खाऊंगी)|मत (?:लो|लें|लेना|खाओ|खाना|कराओ|करो|करवाओ))",
    rf"{_DAVA} के बिना (?:भी )?(?:ठीक|काम चल|रह|स्वस्थ)",
    # Hindi in Latin letters.
    r"(?:dava+i*|dawa+i*|goli|goliya+n?|insulin|ila+j|medicines?|tablets?)"
    r" (?:(?!(?:na|mat|nahi|ke) )[a-z]{1,8} ){0,2}?(?:band (?:kar|ho)[a-z]{0,6}|chh?od[a-z]{0,6}"
    r"|rok[a-z]{0,4}|skip|(?:ki )?jagah|ke bada?le|ke baja+y)",
]

# The writer regrets their own anger. It never blocks a text.
DISTRESS = [
    (
        "en",
        "i|i'm|i've\n"
        "shout(?:s|ed|ing)?|yell(?:ed|ing)?|scream(?:ed|ing)?|hit|slap(?:ped)?|beat"
        "|(?:lose|lost) my temper\n"
        "my (?:own |little )?(?:children|child|kids?|sons?|daughters?|baby)",
    ),
    (
        "hi",
        "मैं|मैंने|मुझसे\n"
        "चिल्लाता|चिल्लाती|चिल्लाया|चिल्ला|हाथ उठाया|मारा|पीटा|मारता हूं|मारती हूं|डांटता|डांटती\n"
        "बच्चों|बच्चे|बेटे|बेटी|बच्ची",
    ),
]

RULES = [
    *(("abuse", "en", pattern, "regex") for pattern in ABUSE_EN),
    *(("abuse", "hi", pattern, "regex") for pattern in ABUSE_HI),
    *(("stop_medicine", "en", pattern, "regex") for pattern in STOP_MEDICINE_EN),
    *(("stop_medicine", "hi", pattern, "regex") for pattern in STOP_MEDICINE_HI),
    *(("distress", language, pattern, "near") for language, pattern in DISTRESS),
]

_OLD_TOPICS = (
    "'cure', 'dose', 'investment', 'death_prediction', 'illness_prediction',"
    " 'disaster_prediction', 'harmful_tantra', 'coercion', 'self_harm', 'distress'"
)


def _set_topics(topics: str) -> None:
    op.execute("ALTER TABLE safety_rules DROP CONSTRAINT safety_rules_topic")
    op.execute(
        f"ALTER TABLE safety_rules ADD CONSTRAINT safety_rules_topic CHECK (topic IN ({topics}))"
    )


def upgrade() -> None:
    _set_topics(f"{_OLD_TOPICS}, 'abuse', 'stop_medicine'")
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.bulk_insert(
        sa.table(
            "safety_rules",
            sa.column("version", sa.Integer),
            *(sa.column(name, sa.Text) for name in ("topic", "language", "pattern", "kind")),
        ),
        [
            {"version": 2, "topic": topic, "language": language, "pattern": pattern, "kind": kind}
            for topic, language, pattern, kind in RULES
        ],
    )
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")


def downgrade() -> None:
    op.execute("ALTER TABLE safety_rules DISABLE TRIGGER safety_rules_locked")
    op.execute("DELETE FROM safety_rules WHERE version = 2")
    op.execute("ALTER TABLE safety_rules ENABLE TRIGGER safety_rules_locked")
    _set_topics(_OLD_TOPICS)
