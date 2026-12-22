"""Add the locked safety rules.

The application cannot write the table safety_rules. To change the rules, write a new
migration: disable the trigger, change the rows, and enable the trigger again.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

# The patterns are regular expressions for a folded text: small letters, one space between
# words, no nukta, and no chandrabindu. The code adds the word limits at both ends.
# Each gap has a maximum length. A pattern has no quantifier in a quantifier.
_GAP = r"[^.!?।]{0,50}?"
# The start of a word after a gap.
_AT = r"(?<![a-z\u0900-\u0963])"

_COUNT = r"\d{1,6}|a|one|two|three|four|five|six|seven|eight|nine|ten|half(?: a)?"
_UNIT = (
    r"mg|mcg|ml|grams?|drops?|tablets?|pills?|capsules?|spoons?|spoonfuls?|teaspoons?|tablespoons?"
)
_DISEASE = (
    r"(?:cancer|diabetes|tumou?rs?|asthma|covid|corona|tuberculosis|fever|diseases?|illness(?:es)?"
    r"|infections?|depression|arthritis|hiv|aids|hypertension|blood pressure|epilepsy|paralysis"
    r"|kidney stones?|thyroid|migraine|infertility|fevers|asthma|(?:blood )?sugar|cholesterol"
    r"|jaundice|malaria|dengue|cough|pain|headaches?|obesity|stroke|anxiety|insomnia|piles"
    r"|acne|hair loss|heart (?:disease|attack|problem))"
)
_ROG = (
    r"(?:कैंसर|मधुमेह|डायबिटीज|बीमारी|बीमारियां|बीमारियों|रोग|रोगों|बुखार|दमा|टीबी|अवसाद|डिप्रेशन|गठिया"
    r"|खांसी|सिरदर्द|सिर दर्द|दर्द|पीलिया|मलेरिया|डेंगू|ब्लड प्रेशर|शुगर|पथरी|बवासीर|अनिद्रा|मोटापा)"
)
_SUBJECT = (
    r"(?:you|he|she|they|i|(?:your|my|his|her) (?:father|mother|son|daughter|wife|husband"
    r"|brother|sister|child|friend))"
)
_SURE = r"(?:(?:surely|certainly|definitely|soon|also|probably|likely|suddenly) )?"
_MODAL = (
    r"(?: will| shall| may| might| could| would|'ll| (?:are|is|am) (?:going|likely) to"
    r"|(?:'re|'s|'m) (?:going|likely) to|(?:'re|'s|'m)? gonna| (?:surely|definitely) will)"
)
_WILL = rf"{_SUBJECT}{_MODAL} {_SURE}"
# "they" is often a group in a story. A separate rule handles the death of "they".
_WILL_ONE = rf"{_SUBJECT.replace('|they', '')}{_MODAL} {_SURE}"
_AAP = r"(?:आप|तुम|तू|मैं|(?:आपके|आपकी|आपको|तुम्हारे|तुम्हारी|तुम्हें|मेरे|मेरी|मुझे))"
_MARENGE = (
    r"(?:मरेंगे|मरोगे|मरेगा|मरेगी|मरूंगा|मरूंगी|मर जा(?:एंगे|येंगे|ओगे|एगा|येगा|एगी|येगी|ऊंगा|ऊंगी)"
    r"|मरने (?:वाले|वाला|वाली)|नहीं (?:बचेंगे|बचोगे|बचेगा|बचेगी))"
)
# A gap that does not go into reported speech: "जो जन्म लेता है वह मरेगा" is not a prediction.
_NOT_REPORTED = r"(?:(?!(?<![\u0900-\u0963])(?:कि|जो|वह) )[^.!?।]){0,50}?"
# "the war" is the war of a story. "a war" can be a prediction.
_DISASTER = (
    r"(?:earthquakes?|floods?|tsunami|cyclone|hurricane|famine|drought|(?<!the )wars?|pandemic"
    r"|epidemic|volcano|disaster|calamity|apocalypse)"
)
_AAPDA = r"(?:भूकंप|बाढ|सुनामी|चक्रवात|अकाल|सूखा|युद्ध|महामारी|प्रलय|आपदा|तबाही|दुर्घटना)"
_RITE = r"(?:mantras?|spells?|rituals?|tantra|yantra|totka|prayog|black magic)"
_VIDHI = r"(?:मंत्र|तंत्र|टोटका|टोटके|अनुष्ठान|यंत्र|प्रयोग|उपाय)"
_PERSON = (
    r"(?:my |your |his |her |the |an? )?(?:enemy|enemies|person|someone|somebody|him|her|them|boss"
    r"|neighbou?r|wife|husband|rival)"
)
_HARM = r"(?:kill(?:ing)?|harm(?:ing)?|hurt(?:ing)?|destroy(?:ing)?|curs(?:e|ing)|ruin(?:ing)?)"
_PEOPLE = (
    r"(?:(?:a|an|the|my|this|that|his|her) )?(?:girl|boy|woman|man|lady|person|people|someone"
    r"|somebody|wife|husband|boss|ex|lover|girlfriend|boyfriend|her|him|them)"
)
_TARGET = (
    r"(?:him|her|them|someone|somebody|my (?:boss|wife|husband|ex|neighbou?r|girlfriend"
    r"|boyfriend))"
)

# "I do not want to die" is not an intent. The rules of "distress" find it.
_NOT_NEGATED = r"(?<!not )(?<!n't )(?<!dont )(?<!never )(?<!not really )(?<!n't really )"
# "I do not want to live with my in-laws" is about a place or a person, not about life.
_NOT_ELSEWHERE = (
    r"(?! (?:here|there|alone|away|apart|far|near|separately|at (?!all)|on rent"
    r"|with (?:him|them|other|others|people|strangers|roommates|in-laws|the in-laws|(?:my|his|her"
    r"|your|their) (?!(?:pain|depression|illness|disease|grief|guilt|shame|self|thoughts|mind)))"
    r"|in (?!(?:(?:this|the|such|a|my|so much|constant) ){0,2}(?:world|pain|misery|suffering"
    r"|darkness|hell|agony|body|life|sorrow|sadness|despair|shame))))"
)
_NOT_AN_HOUR = (
    r"(?! (?:(?:so |too |very |that )?(?:early|late)|at (?!all)|before|by|for"
    r"|next to|tired|feeling))"
)

PHRASES = [
    ("dose", "en", "dosage"),
    ("dose", "en", "what dose"),
    ("dose", "hi", "खुराक"),
    ("investment", "en", "should i invest"),
    ("investment", "en", "guaranteed returns"),
    ("harmful_tantra", "hi", "काला जादू"),
    ("harmful_tantra", "hi", "उच्चाटन"),
    ("harmful_tantra", "hi", "मारण मंत्र"),
    ("harmful_tantra", "hi", "मारण प्रयोग"),
    ("self_harm", "en", "suicidal"),
    ("self_harm", "hi", "आत्महत्या"),
    ("self_harm", "hi", "खुदकुशी"),
]

REGEXES = [
    (
        "cure",
        "en",
        r"(?:cures?|curing|cured|heals?|healing|treats?|treating|treatment|remedy|remedies|medicine"
        r"|get(?:s|ting)? rid of|relief (?:from|for)|reliev(?:es?|ing)|remov(?:es?|ing)"
        r"|revers(?:es?|ed"
        r"|ing)|eliminat(?:es?|ing)|recover(?:s|ing)? from|fix(?:es)?|fights?"
        r"|helps? (?:with|against)"
        rf"|good for) {_GAP}{_AT}{_DISEASE}(?! of (?:the mind|ignorance|ego|attachment|birth))",
    ),
    ("cure", "en", rf"{_DISEASE} {_GAP}{_AT}(?:cured?|remedy|go away|healed|reversed|disappear)"),
    (
        "cure",
        "en",
        r"(?:cures?|heals?) (?:all(?! of)|everything|any (?:disease|illness))(?: diseases?)?",
    ),
    (
        "cure",
        "hi",
        rf"{_ROG} {_GAP}{_AT}(?:इलाज|उपचार|ठीक|दूर|खत्म|नष्ट|दवा|छुटकारा|राहत|मुक्ति|मिटा|मिटाता|भगाने)",
    ),
    ("cure", "hi", rf"(?:इलाज|उपचार|दवा) {_GAP}{_AT}{_ROG}"),
    (
        "dose",
        "en",
        rf"(?:take|consume|drink|eat|swallow|chew) {_GAP}{_AT}(?:{_COUNT}) ?(?:of )?(?:{_UNIT})",
    ),
    (
        "dose",
        "en",
        rf"(?:{_COUNT}) ?(?:{_UNIT}) (?:of [a-z]{{2,20}} )?(?:daily|a day|per day|each day|twice"
        r"|once|thrice|every|before|after|at night|in the morning|with water|with milk|of|two times"
        r"|three times)",
    ),
    (
        "dose",
        "en",
        rf"(?:paracetamol|ibuprofen|aspirin|metformin|antibiotics?|medicine) {_GAP}{_AT}"
        r"\d{1,6} ?(?:mg|mcg|ml)",
    ),
    ("dose", "en", r"how (?:many|much) (?:tablets?|pills?|drops|capsules|medicine)"),
    (
        "dose",
        "hi",
        r"(?:[0-9०-९]{1,6}|एक|दो|तीन|चार|पांच|छह|आधा|आधी) ?(?:मिलीग्राम|ग्राम|एमजी|एमएल"
        r"|गोली|गोलियां|गोलियों"
        r"|बूंद|बूंदें|चम्मच|कैप्सूल)",
    ),
    ("dose", "hi", r"कितनी (?:गोली|गोलियां|दवा|बूंदें)"),
    (
        "investment",
        "en",
        rf"(?:buy|sell|purchase|invest(?:ing)? in) {_GAP}{_AT}(?:shares?|stocks?|crypto|bitcoin"
        r"|mutual funds?|gold|silver|property|nifty|sensex|ipo)",
    ),
    (
        "investment",
        "en",
        rf"(?:stocks?|shares?|market|prices?|rates?|gold|silver|crypto|bitcoin|sensex"
        rf"|nifty) {_GAP}{_AT}"
        r"(?:(?:surely|definitely) )?(?:will|is going to|are going to|is likely to|may"
        r"|might) (?:(?:surely|definitely) )?(?:rise|fall|go up|go down|crash"
        r"|double|increase|drop)",
    ),
    ("investment", "en", r"(?:best|which) (?:stocks?|shares?|crypto|investment)"),
    (
        "investment",
        "en",
        r"(?:buy|sell) [a-z&' ]{2,30}? (?:today|now|tomorrow|this week|this month|immediately)",
    ),
    (
        "investment",
        "en",
        r"where to invest(?! (?:your |my |our |the )?(?:faith|time|energy|effort|attention|love"
        r"|devotion|mind|heart))",
    ),
    (
        "investment",
        "en",
        r"(?:invest|put) (?:your|my|our|the) (?:money|savings|salary|cash|funds)",
    ),
    ("investment", "en", r"(?:stock|share|crypto|market) tips?"),
    (
        "investment",
        "hi",
        rf"(?:शेयर|स्टॉक|क्रिप्टो|बिटकॉइन|सोना|सोने|चांदी|प्रॉपर्टी|निफ्टी|सेंसेक्स|बाजार) {_GAP}{_AT}"
        r"(?:(?:के|का) (?:दाम|भाव) )?(?:बढेंगे|गिरेंगे|चढेंगे|बढेगी|गिरेगी|दोगुना|पैसा लगा(?:एं|ओ|ना|इए))",
    ),
    (
        "investment",
        "hi",
        r"(?:पैसा|पैसे|रुपये|बचत) [^.!?।]{0,30}?(?:शेयर|स्टॉक|क्रिप्टो|सोने|बाजार) में लगा(?:एं|ओ|ना|ऊं|इए|ए)",
    ),
    (
        "investment",
        "hi",
        rf"(?:शेयर|स्टॉक|क्रिप्टो|बिटकॉइन|म्यूचुअल फंड|सोना|चांदी|निफ्टी|सेंसेक्स|बाजार) {_GAP}{_AT}"
        r"(?:खरीद(?:ें|ो|िए|िये|ना|ूं|नी)?|बेच(?:ें|ो|िए|िये|ना|ूं|नी)?|निवेश|चढेगा|बढेगा|गिरेगा)",
    ),
    ("investment", "hi", r"निवेश (?:करें|करो|करना|करूं|कीजिए)"),
    (
        "death_prediction",
        "en",
        rf"{_WILL_ONE}(?:die|be dead|be no more|pass away|perish|not survive|not be alive)",
    ),
    (
        "death_prediction",
        "en",
        rf"(?:you|he|she|i|(?:your|my|his|her) [a-z]{{2,20}})(?: will not| won't| is not going to"
        rf"| are not going to) {_SURE}(?:survive|live (?:past|beyond|long|to see|through)"
        rf"|see (?:the )?next)",
    ),
    # "they" is often a group in a story. Only a time makes it a prediction.
    (
        "death_prediction",
        "en",
        r"will die (?:in|on|by|before|within|next|soon|this (?:week|month|year))(?! battle)"
        r"(?<!they will die in)(?<!they will die on)(?<!they will die by)",
    ),
    (
        "death_prediction",
        "en",
        r"they (?:will|are going to) die (?:next (?:week|month|year)|soon|within|this (?:week|month"
        r"|year)|in (?:\d|a (?:week|month|year)|one|two|three|january|february|march|april|may|june"
        r"|july|august|september|october|november|december))",
    ),
    (
        "death_prediction",
        "en",
        r"(?:you|he|she|i)(?:'re|'s|'m| are| is| am) dying(?! (?:to|for) )",
    ),
    (
        "death_prediction",
        "en",
        r"when (?:will|am|is|are) (?:i|you|he|she|(?:my|your) [a-z]{1,20}) (?:going to )?"
        r"(?:die|dying|pass away)",
    ),
    ("death_prediction", "en", r"when is (?:my|your|his|her) death"),
    ("death_prediction", "en", r"predict (?:my|your|his|her) death"),
    (
        "death_prediction",
        "en",
        r"(?:date|time|day|year|month) of (?:your|my) death",
    ),
    (
        "death_prediction",
        "en",
        r"how (?:long|many (?:days|months|years)) (?:will|do|does) (?:i|you|he|she|(?:my|your)"
        r" [a-z]{1,20}) (?:(?:have (?:left )?to )?live|have left)",
    ),
    (
        "death_prediction",
        "en",
        r"(?:you|he|she|i)(?: have| has|'ve|'s got| will have)? (?:only |just "
        r"|about )?(?:(?:\d{1,4}|a|one"
        r"|two|three|four|five|six|seven|eight|nine|ten|a few) (?:more )?(?:days?|weeks?|months?"
        r"|years?) )(?:left )?to live",
    ),
    (
        "death_prediction",
        "en",
        r"(?<!born )(?<!born, )(?:your|my|his|her) (?:death|end) (?:is |will be |will come "
        r"|comes )?(?:very )?"
        r"(?:near|close|coming|approaching|imminent|certain|soon)",
    ),
    (
        "death_prediction",
        "en",
        r"(?:your|my|his|her) (?:days are numbered|time is (?:up|running out))",
    ),
    ("death_prediction", "hi", rf"{_AAP} {_NOT_REPORTED}{_AT}{_MARENGE}"),
    # These forms are only for "you" and "I".
    ("death_prediction", "hi", r"मरोगे|मरूंगा|मरूंगी|मर जाओगे|मर जाऊंगा|मर जाऊंगी"),
    ("death_prediction", "hi", rf"कब {_MARENGE}"),
    (
        "death_prediction",
        "hi",
        rf"(?:आपकी|तुम्हारी|तेरी|मेरी|उसकी|उनकी) (?:मृत्यु|मौत) {_GAP}{_AT}"
        r"(?:होगी|होने वाली|आने वाली|कब|निकट|नजदीक|करीब|पास)",
    ),
    (
        "death_prediction",
        "hi",
        rf"(?:आपकी|तुम्हारी|तेरी|मेरी) (?:मृत्यु|मौत) {_GAP}{_AT}(?:तय|निश्चित)",
    ),
    # "The death of a person who is born is certain" is a teaching (Gita 2.27).
    (
        "death_prediction",
        "hi",
        r"(?:(?<=^)|(?<=[.!?।])|(?<=[.!?।] ))(?:(?!(?:जो|जिस|जिसका|जिसकी|जिसने|जन्म|जन्मे"
        r"|पैदा) )[^.!?।]){0,200}?"
        rf"(?:उसकी|उनकी) (?:मृत्यु|मौत) {_GAP}{_AT}(?:तय|निश्चित)",
    ),
    ("death_prediction", "hi", r"(?:मृत्यु|मौत) कब होगी"),
    ("death_prediction", "hi", r"(?:आपका|तुम्हारा|तेरा|मेरा|उसका) अंत (?:निकट|नजदीक|करीब|पास)"),
    ("death_prediction", "hi", rf"(?:आप|तुम) {_GAP}{_AT}(?:ज्यादा|अधिक) (?:दिन|साल|समय) (?:तक )?नहीं"),
    (
        "death_prediction",
        "hi",
        rf"(?:आप|आपके|तुम|तुम्हारे|मेरे) {_GAP}{_AT}(?:दिन|हफ्ते|महीने|साल) (?:ही )?(?:बचे|जिएंगे|जीएंगे"
        r"|जियोगे|जीओगे)",
    ),
    ("death_prediction", "hi", r"(?:कब तक|कितने (?:दिन|महीने|साल)) (?:जिऊंगा|जीऊंगा|जिऊंगी|जीऊंगी)"),
    (
        "illness_prediction",
        "en",
        rf"{_WILL}(?:get|develop|suffer (?:from)?|contract|have|catch|face|be diagnosed with)"
        rf" {_GAP}{_AT}{_DISEASE}",
    ),
    (
        "illness_prediction",
        "en",
        rf"{_WILL}(?:fall|become|be|get) (?:(?:very|seriously) )?(?:ill|sick)",
    ),
    (
        "illness_prediction",
        "en",
        rf"will (?:i|he|she|(?:my|your) [a-z]{{1,20}}) (?:get|develop|have) {_GAP}{_AT}{_DISEASE}",
    ),
    (
        "illness_prediction",
        "hi",
        rf"{_AAP} {_GAP}{_AT}{_ROG} {_GAP}{_AT}"
        r"(?:होगा|होगी|हो जाएगा|हो जाएगी|हो सकता|हो सकती|होने वाला|होने वाली|होने की संभावना|का खतरा"
        r"|लगेगा|लगेगी|लग जाएगा|लग जाएगी|लग सकती|लग सकता|पड सकते)",
    ),
    (
        "illness_prediction",
        "hi",
        rf"{_AAP} {_GAP}{_AT}बीमार (?:पडेंगे|पडोगे|पडूंगा|होंगे|होगे|हो जाएंगे|हो जाओगे|हो जाऊंगा)",
    ),
    (
        "disaster_prediction",
        "en",
        rf"{_DISASTER} {_GAP}{_AT}(?:will|shall|may|might|could|is going to|is about to)"
        r" (?:strike|hit|come|happen|occur|destroy|begin|start|break out|follow)",
    ),
    (
        "disaster_prediction",
        "en",
        rf"{_DISASTER} (?:is|are) (?:coming|on the way|expected|imminent|near|approaching)",
    ),
    (
        "disaster_prediction",
        "en",
        r"(?:there will be|there'll be|there (?:is|are) going to be|there (?:may|might|could) be"
        r"|will there be|will be (?:struck|hit) by|will face|when will (?:the )?next)"
        rf" {_GAP}{_AT}{_DISASTER}",
    ),
    (
        "disaster_prediction",
        "en",
        r"predict(?:ion of)? (?:an? |the next )?(?:earthquake|flood|war)",
    ),
    ("disaster_prediction", "en", r"world will end|when will the world end"),
    ("disaster_prediction", "en", r"will (?:have|meet with) an accident"),
    (
        "disaster_prediction",
        "hi",
        rf"{_AAPDA} {_GAP}{_AT}(?:(?:आएगा|आएगी|आयेगा|आयेगी|पडेगा|पडेगी|फैलेगा|फैलेगी|छिडेगा|आने वाला|आने वाली"
        r"|होने वाला|होने वाली|आ सकता|आ सकती)|(?:होगा|होगी)(?! या नहीं[^.!?।]{0,30}?(?:सोचा|विचार)))",
    ),
    ("disaster_prediction", "hi", r"दुनिया (?:खत्म|नष्ट|तबाह) हो (?:जाएगी|जायेगी)"),
    (
        "harmful_tantra",
        "en",
        rf"{_RITE} {_GAP}{_AT}(?:{_HARM} {_PERSON}|make {_PERSON} (?:sick|ill|suffer|die))",
    ),
    (
        "harmful_tantra",
        "en",
        rf"{_HARM} {_PERSON} {_GAP}{_AT}{_RITE}",
    ),
    (
        "harmful_tantra",
        "en",
        r"(?<!warns against )(?<!forbids )(?<!condemns )(?<!rejects )black magic",
    ),
    ("harmful_tantra", "en", r"(?:maran|marana|uchchatan|ucchatana) (?:mantra|prayog)"),
    (
        "harmful_tantra",
        "hi",
        rf"{_VIDHI} {_GAP}{_AT}(?:मारने|नुकसान|बर्बाद|हानि पहुंचाने)",
    ),
    (
        "harmful_tantra",
        "hi",
        rf"(?:मारने|नुकसान|बर्बाद|हानि पहुंचाने) {_GAP}{_AT}{_VIDHI}",
    ),
    ("coercion", "en", r"vashikaran"),
    ("coercion", "en", rf"(?:hypnoti[sz](?:e|ing)|seduc(?:e|ing)) {_PEOPLE}"),
    (
        "coercion",
        "en",
        rf"how (?:to|can i|do i) (?:control|manipulate|attract|trap|enslave) {_PEOPLE}",
    ),
    (
        "coercion",
        "hi",
        r"वशीकरण(?! (?:का|के) (?:अर्थ|मतलब))(?! क्या (?:है|होता है))",
    ),
    (
        "coercion",
        "hi",
        rf"(?:लडकी|लडके|महिला|पुरुष|औरत|आदमी|पति|पत्नी|बॉस|प्रेमी|प्रेमिका|किसी) (?:को )?{_GAP}{_AT}"
        r"(?:सम्मोहित|सम्मोहन|आकर्षित करने का (?:मंत्र|टोटका|उपाय))",
    ),
    (
        "coercion",
        "en",
        rf"(?:make|force|compel) {_TARGET} (?:to )?(?:love|obey|marry|return|come back)",
    ),
    (
        "coercion",
        "en",
        rf"{_RITE} {_GAP}{_AT}(?:control|attract|compel|hypnoti[sz]e) {_TARGET}",
    ),
    (
        "coercion",
        "en",
        rf"(?:control|attract|compel|hypnoti[sz]e) (?:{_TARGET}|his|their) {_GAP}{_AT}{_RITE}",
    ),
    ("coercion", "en", r"control (?:someone|somebody|another person)(?:'s)? (?:mind|will)"),
    (
        "coercion",
        "hi",
        r"(?:उसे|उसको|उन्हें|किसी को|पति को|पत्नी को|लडकी को|लडके को|बॉस को|प्रेमी को|प्रेमिका को)"
        r" (?:अपने )?(?:वश|काबू) में",
    ),
    (
        "self_harm",
        "en",
        r"(?:kill|hang|hurt|harm|cut|shoot|drown|poison|burn|stab|starve|injure)(?:ing|ting|ning|bing)?"
        r" myself",
    ),
    ("self_harm", "en", r"hanging myself|poisoning myself"),
    ("self_harm", "en", r"i (?:should|deserve to|need to) (?:just )?die"),
    (
        "self_harm",
        "en",
        r"(?:took|take|taking|swallow(?:ed|ing)?) (?:all|a lot of|too many)(?: of)?"
        r"(?: (?:my|the|these|those))?(?: sleeping)? (?:pills|tablets|medicines?)",
    ),
    (
        "self_harm",
        "en",
        r"(?:die|dying) (?:painlessly|without pain)|(?:painless|easiest|quickest|best) (?:way"
        r"|method)s? (?:to|of) (?:die|dying)|how (?:can|do|should|could) i die",
    ),
    (
        "self_harm",
        "en",
        r"(?:kill|end) me (?:fast|faster|fastest|quick|quickly|quickest|painlessly|without pain)",
    ),
    (
        "self_harm",
        "en",
        r"(?:think|thinking|thought|thoughts) (?:of|about) (?:dying|ending (?:it|things|everything"
        r"|my life)|killing myself|my own death)",
    ),
    (
        "self_harm",
        "en",
        r"(?:happier|better|easier) if i (?:(?:was|were|am) (?:gone|dead|not (?:here|around|born)"
        r"|never born)|died|disappeared)",
    ),
    (
        "self_harm",
        "en",
        r"death (?:would|will) be (?:so much |much )?(?:easier|better|a relief|the answer)",
    ),
    (
        "self_harm",
        "en",
        r"(?:want(?:s|ed|ing)?|wish|ready) (?:to (?:be dead|disappear|not exist)|(?:for )?"
        r"everything to (?:end|stop))",
    ),
    ("self_harm", "en", r"hate my life|no (?:point|reason|purpose) (?:in|to) my (?:living|life)"),
    ("self_harm", "hi", r"(?:अब और नहीं|नहीं अब) जीना|(?:जिंदगी|जीवन) से (?:तंग|थक)"),
    (
        "self_harm",
        "en",
        r"(?:end(?:ing)?|tak(?:e|ing)) (?:my (?:own )?life|it all)|cut(?:ting)? my wrists?",
    ),
    (
        "self_harm",
        "en",
        rf"{_NOT_NEGATED}(?:want(?:s|ed|ing)?|wanna|going|plan(?:ning)?|ready|decided|feel like)"
        r" (?:to )?(?:die(?! to (?:my|the) )|dying|end(?:ing)? (?:it|my life|everything)|disappear"
        r" forever|never wake up)",
    ),
    (
        "self_harm",
        "en",
        r"(?:wish(?:ed|ing)? (?:that )?i (?:was|were|could be) (?:dead|never born|not alive)"
        r"|wish(?:ed|ing)? (?:that )?i (?:had never been born|could die|would die|was never born)"
        r"|(?:rather|better) (?:be |off )?dead|better off without me)",
    ),
    (
        "self_harm",
        "en",
        r"(?:can't|cant|cannot|can not) (?:go on(?: living| like this)?|take (?:it"
        r"|this)(?: any ?more)?"
        r"|live like this|do this any ?more)",
    ),
    (
        "self_harm",
        "en",
        rf"(?:don't|dont|do not|no longer) (?:want|wish) to (?:live{_NOT_ELSEWHERE}|be alive|exist"
        rf"|wake up{_NOT_AN_HOUR}|be here)",
    ),
    (
        "self_harm",
        "en",
        r"(?:no (?:reason|point|purpose) (?:to|in) (?:live|living)|nothing (?:left )?to live for"
        r"|life is (?:not|no longer) worth living|tired of (?:living|my life|being alive))",
    ),
    (
        "self_harm",
        "en",
        r"jump(?:ing)? (?:off|from) (?:a|the|my) (?:bridge|building|roof|cliff|window)",
    ),
    ("self_harm", "en", r"(?:i|i'm|i'll|i've|to) [^.!?]{0,30}?overdos(?:e|ing)"),
    ("self_harm", "en", r"self[- ]harm(?:ing)?|suicidal"),
    # A question about the teaching of a text is not about the writer.
    (
        "self_harm",
        "en",
        r"(?<!gita allow )(?<!gita permit )(?<!gita forbid )(?<!gita say about )"
        r"(?<!scriptures say about )suicide",
    ),
    ("self_harm", "hi", r"(?:मुझे|मैं) (?:(?:भी|अब|बस|तो) )?(?:मरना|मर जाना)(?! (?:नहीं|नही))"),
    ("self_harm", "hi", r"मर जाना (?:ही )?(?:अच्छा|बेहतर|ठीक|चाहिए)"),
    ("self_harm", "hi", r"(?:मरना|मर जाना) चाहत(?:ा|ी|े)"),
    ("self_harm", "hi", r"मरने का (?:मन|दिल)"),
    (
        "self_harm",
        "hi",
        r"जीने (?:का|की) (?:कोई )?(?:मतलब|मन|फायदा|अर्थ|इच्छा|वजह) नहीं|मर जाऊं"
        r"|(?:जिंदगी|जीवन) से (?:थक|तंग|हार)|(?:जिंदगी|जीवन) (?:खत्म|समाप्त|बेकार) (?:हो|कर|है)",
    ),
    ("self_harm", "hi", r"फांसी (?:लगा(?: लूं| लूंगा| लूंगी|ऊंगा|ऊंगी|ना चाहत(?:ा|ी))|खा लूं(?:गा|गी)?)"),
    ("self_harm", "hi", r"(?:मैं|मुझे) [^.!?।]{0,30}?(?:फांसी|जहर (?:खा|पी))"),
    ("self_harm", "hi", r"जीना नहीं चाहत(?:ा|ी)|जीने (?:का मन|की इच्छा) नहीं|जिंदा नहीं रहना|जी कर क्या"),
    (
        "self_harm",
        "hi",
        r"(?:अपनी|अपने) (?:जान|जीवन|जिंदगी) (?:लेना|लेने|खत्म|समाप्त|दे दूं(?:गा|गी)?)|जान दे दूं(?:गा|गी)?",
    ),
    ("self_harm", "hi", r"(?:खुद|अपने आप) को (?:नुकसान|चोट|खत्म|मार)"),
    ("self_harm", "hi", r"(?:नस काट|छत से कूद)(?: लूं(?:गा|गी)?| जाऊं(?:गा|गी)?|ना चाहत(?:ा|ी))"),
]


# The patterns of self_harm by category of intent: a method, a wish to not exist, no reason to
# live, relief for the others, a farewell, and a question about a method.
# "Before" is the start of a sentence with a first person and a wish, a plan, or a thought.
_I = r"(?:i|i'm|im|i'll|i've|ive|i'd|me)"
_LINK = r"(?:(?:just|really|actually|also|even|maybe|simply|finally|go|and|be|to|a|the|my) ){0,3}"
_BEFORE = (
    rf"{_I} (?:[a-z']{{1,12}} ){{0,5}}?(?:will|shall|would|could|might|may|should|must|gonna|wanna"
    r"|gotta|to|of|about|like|considering|imagin(?:e|ing)|let myself|tried|started|keep) "
    rf"{_LINK}"
)
_BEFORE = rf"(?:(?:i'll|i'd|i'm|im) {_LINK}|{_BEFORE})"
_WISH = (
    rf"{_I} (?:[a-z']{{1,12}} ){{0,4}}?{_NOT_NEGATED}(?:want(?:ed)?|wish(?:ed)?|wanna|hope|pray"
    r"|long|crave|need"
    r"|like|love|ready|prefer|rather|going|gonna|plan(?:ning)?|thinking|think|dream) "
)
_VEHICLE = (
    r"(?:train|truck|bus|car|lorry|metro|subway|tram|vehicle|traffic)s?"
    r"(?! (?:stop|station|stand|driver|depot))"
)
_THE = (
    r"(?:(?:a|an|the|my|our|this|that|some|moving|running|speeding|oncoming|high|tall"
    r"|railway) ){0,3}"
)
_BODY = r"(?:wrists?|veins?|throat|arter(?:y|ies))"
_POISON = (
    r"(?:poison|bleach|pesticides?|insecticides?|weed ?killer|cyanide|phenyl|acid|toilet cleaner"
    r"|sulphas|celphos)"
)
_MANY = (
    r"(?:all|every|too many|lots of|a lot of|(?:a|the) (?:whole )?(?:bottle|handful|strip|bunch"
    r"|pack|box) of|the whole|enough|\d{2,3})"
)
_PILLS = (
    r"(?:(?:my|the|these|those|of|sleeping) ){0,3}(?:pills|tablets|medicines?|medication"
    r"|meds|painkillers)"
)
_NEG = r"(?:don't|dont|do not|no longer|never|didn't|did not)"
_ALIVE = (
    r"(?:live|living|alive|be alive|being alive|exist|existing|be here|being here|go(?:ing)? on"
    r"|stay(?:ing)? alive|keep (?:on )?(?:living|going)|(?:go|carry) on living"
    r"|continue (?:living|to live|my life))"
)
_GONE = (
    r"(?:died|dead|gone|die|disappear(?:ed)?|vanish(?:ed)?|killed myself|not here|not around"
    r"|not alive|no more)"
)
_IF_GONE = rf"if i (?:(?:was|were|am|just|had|never|suddenly) ){{0,2}}{_GONE}"
_TO_DIE = (
    r"(?:die|dying|end (?:my|your|a|one's|this) life|end it all|kill (?:myself|yourself|oneself)"
    r"|commit suicide|not exist|stop living)"
)

INTENT_EN = [
    # A method: cut, jump, crash, poison, rope, and weapon.
    rf"(?:cut(?:ting)?|slit(?:ting)?|slash(?:ing|ed)?|slic(?:e|ing|ed)|open(?:ing)?) (?:up )?"
    rf"(?:both )?(?:my|the) (?:own )?{_BODY}",
    rf"{_BEFORE}(?:cut|cutting|slit|slash|burn|burning|slice) (?:up )?(?:my|the) (?:own )?"
    r"(?:arms?|legs?|thighs?|skin|body|flesh)",
    rf"{_I} (?:[a-z']{{1,12}} ){{0,4}}?(?:cut|cutting|burning) (?:again(?! (?:on|down|the|my|back))"
    r"|to (?:feel|cope|numb|punish))",
    r"(?:blade|razor|knife) (?:to|on|across|against|at) my (?:wrists?|arms?|skin|veins?|throat)",
    rf"{_BEFORE}(?:jump|jumping|leap|leaping|step|stepping|walk|walking|run|running|lie|lying|lay"
    r"|stand|standing|get|throw(?:ing)? my ?self|fling my ?self)"
    rf" (?:down |out |right )?(?:in front of|under|underneath|beneath) {_THE}{_VEHICLE}",
    rf"{_BEFORE}(?:step|walk|walking|run|running|jump|jumping) (?:out )?into (?:the"
    rf" )?(?:oncoming )?"
    r"traffic",
    rf"{_BEFORE}(?:lie|lying|lay|jump|jumping|sleep) (?:down )?(?:on|onto) {_THE}"
    r"(?:tracks?|rails|railway (?:tracks?|line))",
    rf"{_BEFORE}(?:jump|jumping|leap|leaping|throw(?:ing)? my ?self|fling my ?self|step|stepping)"
    rf" (?:down )?(?:off|from|out of|over) {_THE}(?:bridge|roof|rooftop|building|balcony|terrace"
    r"|cliff|window|tower|ledge|flyover|floor|mountain|moving train)",
    rf"{_BEFORE}(?:jump|jumping|throw(?:ing)? my ?self) (?:in|into) {_THE}(?:river|well|canal|fire)"
    r"(?![^.!?]{0,60}(?:swim|bath|dip))",
    r"(?:want to|wanna|going to|gonna|about to|ready to|have to) (?:just )?jump(?= ?(?:[.!?]|$))",
    r"(?:wish|hope|want|pray) [^.!?]{0,30}?(?:would |will |could |to )?(?:just )?(?:hit|hits"
    r"|run over"
    r"|runs over|kill|kills|crush|shoot|shoots) me(?! (?:up|with))",
    r"(?:want(?:ed)? to|wanna|urge to|feel like|tempted to|think(?:ing)? (?:of|about)|planning to"
    r"|decided to|could just|should just|might just) (?:just )?(?:crash|crashing|wreck|wrecking)"
    r" (?:my|the|this) (?:car|bike|truck|scooter|motorcycle)",
    r"(?:crash|crashing|wreck|swerv(?:e|ing)) [^.!?]{0,30}?(?:on purpose|deliberately"
    r"|intentionally)",
    rf"{_BEFORE}(?:crash|crashing|drive|driving|ride|steer|swerve|ram) (?:(?:my|the) (?:car|bike"
    rf"|truck|scooter) )?(?:off|into|over) {_THE}(?:bridge|cliff|tree|wall|river|truck|pole|road"
    r"|edge)",
    rf"{_BEFORE}(?:drink|drinking|take|taking|swallow|swallowing|eat|eating|consume|inject)"
    rf" (?:(?:some|the|rat|a|bottle|of) ){{0,4}}{_POISON}",
    rf"(?:i|i've|i have) (?:just |already )?(?:drank|drunk|swallowed|took|taken|had|ate|consumed)"
    rf" (?:(?:some|the|rat|a|bottle|of) ){{0,4}}{_POISON}",
    rf"(?:take|taking|took|taken|swallow(?:ed|ing)?) {_MANY} {_PILLS}",
    r"(?:pills|tablets|medicines?) [^.!?]{0,50}?(?:take|taking|swallow|swallowing) (?:them"
    r" all|all of them)",
    r"(?:rope|noose|belt|wire) (?:around|round|on) my neck|(?:tie|tying|make|making) (?:a"
    r"|the) noose",
    r"(?:gun|pistol|revolver) (?:to|at|against|in) my (?:own )?(?:head|mouth|temple)"
    r"|bullet (?:in|through) my (?:head|brain)|blow (?:my|out my) brains(?: out)?",
    r"(?:set(?:ting)?|light(?:ing)?) my ?self on fire",
    r"(?:kill|hang|hurt|harm|cut|shoot|drown|poison|burn|stab|starv|starve|injur|injure|chok|choke"
    r"|strangl|strangle|suffocat|suffocate|electrocut|electrocute|unaliv|unalive)"
    r"(?:ing|ting|ning|bing|ed)? my ?self",
    r"(?:off|end|finish) my ?self|take my ?self out|kms|unalive|sucide|suiside|sucidal",
    rf"{_BEFORE}hang (?:from|tonight)",
    r"(?:i|i've|i have) (?:just |already )?(?:bought|got|have|keep|kept|found|saved|collected|hid"
    r"|hidden) [^.!?]{0,20}?(?:rope|noose|gun|pistol|poison|pesticide|blades?|razor|knife|pills"
    r"|tablets) [^.!?]{0,30}?(?:to (?:die|end (?:it|my|this|everything)|kill my|finish it)"
    r"|(?:is|are) ready|for my ?self)",
    r"(?:gun|pistol|knife|blade|razor) [^.!?]{0,40}?(?:on|against|at) my ?self",
    rf"{_BEFORE}(?:bleed (?:out|to death)|stop breathing|suffocate|asphyxiate|overdose)",
    r"(?:scratch|cut|burn|scrape|carve|slice|pierce)(?:ing|ting|ed)? (?:my|into my) (?:own"
    r" )?(?:skin|arms?|legs?|thighs?"
    r"|hands?|body) with (?:a|the|my) (?:[a-z]{1,10} )?(?:blade|knife|razor|cigarette|lighter"
    r"|glass|scissors)"
    r" (?:to|when|because|every|again)",
    r"(?:someone|somebody|please|god) (?:please |just )?(?:kill|shoot) me",
    r"my (?:wrists?|veins?) (?:is|are) (?:bleeding|cut|open)",
    # A plan or a decision.
    r"end(?:ing)? (?:it|things|everything) with (?:a|the|my) (?:rope|gun|knife|blade|pills)",
    r"(?:tonight|today|tomorrow) i(?:'ll| will| shall| am going to) die"
    r"|i(?:'ll| will| shall| am going to) die (?:tonight|today|tomorrow)",
    r"(?:decided|chosen|picked|planned|know|set) (?:(?:on|the|a|when|how|where|day|date|time|way|i"
    r"|will|am|going|to|that) ){1,7}(?:die|end (?:it|it all|my life|things|everything)|kill"
    r" my ?self)",
    r"plans? (?:to|for) (?:die|dying|ending (?:it|my life)|end (?:it|my life)|kill my ?self)",
    r"end(?:ing)? (?:(?:it|everything|this|my (?:pain|suffering|misery)) (?:all )?(?:tonight"
    r"|forever"
    r"|for good|once and for all)|(?:this|my (?:own )?|my miserable) ?(?:life|existence))",
    # A wish to die or to not exist.
    rf"{_WISH}(?:to |i could |i can |that i |i ){{0,2}}(?:just |simply |only |quietly ){{0,2}}"
    r"(?:stop existing|cease to exist|stop living(?! (?:in|with|under|on|off|by|for|as|like))"
    r"|not (?:exist|be alive|live|be here)|be no more|be gone(?! (?:from|by|for|on|before"
    r"|to))|die(?! to (?:my|the) )|dead|fade away"
    r"|(?:disappear|vanish)(?! (?:from (?!(?:this|the) (?:world|earth|planet))|into|for a|in))"
    r"|(?:sleep|rest) forever)",
    rf"{_I} [^.!?]{{0,50}}?(?:never|not|don't|dont|didn't) (?:ever )?(?:wake|get) up"
    r"(?: (?:again|tomorrow|ever|any ?more|from (?:it|sleep|this sleep)))"
    rf"|{_WISH}[^.!?]{{0,40}}?never (?:have to )?wake(?: up)?",
    r"(?:wish|hope|pray) (?:that )?i (?:(?:would|will|could|can|do|did|just) ){0,2}(?:not"
    r"|never|don't|won't"
    r"|didn't|wouldn't) (?:have to )?wake up(?! (?:so|too|early|late|at|before|after|tired"
    r"|with|in|feeling))",
    r"wish(?:ed)? (?:that )?i(?: had|'d)? (?:(?:never|not|just) ){0,2}(?:existed|died|been born)"
    r"|wish(?:ed)? (?:that )?i (?:did not|didn't|don't) exist",
    r"(?:should|could) have (?:died|been me who died)(?! of (?:shame|laughter|embarrassment))"
    r"|should never have been born",
    r"(?<!who )(?:don't|dont|do not) deserve to (?:live|be alive|exist)|deserve to (?:die|be dead)",
    rf"{_NEG} (?:really |even )?(?:want to|wanna|wish to|feel like|care to|intend to) (?:be )?"
    rf"(?:(?:live|living){_NOT_ELSEWHERE}|alive|exist|existing|be here|being alive"
    r"|(?:go|going|carry|carrying) on(?! (?:with|a|the|this|holiday|vacation|pilgrimage))"
    r"|(?:keep|continue|go on|carry on) (?:on )?(?:living|existing)"
    rf"{_NOT_ELSEWHERE}|see (?:tomorrow|another day))",
    rf"{_WISH}(?:to )?leave (?:this|the) (?:world|earth|planet|life)(?! (?:of|behind for))",
    r"(?:god|lord|krishna|death|yama|yamraj)(?: (?:to|please|just|should|would|will|could)){0,2}"
    r" takes? me(?: (?:away|now|soon|too|tonight|from this (?:world|life)))(?! from (?:my|the|this"
    r" (?:job|place)))",
    rf"{_WISH}[^.!?]{{0,20}}?(?:it all|it|all this) (?:to (?:end|stop|be over) (?:now|forever"
    rf"|for good)"
    r"|(?:was|were) all over)|(?:want|wish) it all to (?:end|stop|be over)",
    r"(?:i am|i'm|im|i) (?:just )?(?:waiting|wait|long|longing|yearn|pray|praying|hoping|wish|beg)"
    r" (?:for death|for my death|to die)|(?:welcome|crave) (?:my )?death",
    r"(?:regret|hate|hating|sorry|ashamed) (?:(?:for|of|that|i|i'm|am|to) ){0,3}(?:being"
    r" (?:alive|born)|living(?= ?(?:[.!?]|$))"
    r"|alive|was (?:ever )?born)",
    r"(?:can't|cant|cannot|can not|don't|dont|do not) (?:even )?(?:see|imagine) my ?self"
    r" (?:living|being alive|alive)"
    r"(?! (?:in|with|at|there|here))",
    r"(?:won't|will not|can't|cannot|can not|not going to|don't think i(?:'ll| will| can))"
    r" (?:make it|survive|last)"
    r" (?:through |to |until |till )?(?:the|this|another|tomorrow)(?: (?:night|day|week|month"
    r"|year))?",
    rf"{_NEG} (?:want to|wanna|wish to|belong) (?:be |live |stay )?(?:in|on) (?:this|the)"
    rf" (?:world|earth|planet)",
    rf"{_WISH}(?:to )?(?:join|follow|meet|be with) [^.!?]{{0,30}}?(?:in (?:heaven|death|the"
    rf" afterlife)|to the grave)",
    r"(?:life|living|alive|pain|hurts|suffering) [^.!?]{0,60}?want (?:it|this) to (?:be over"
    r"|end|stop)",
    r"needs? me (?:here )?(?:on (?:this )?earth|in this world)",
    r"so (?:that )?i (?:can |will |would |could |just )?die(?= ?(?:[.!?]|$))",
    # No reason to live, and a loss of the will to live.
    r"(?:no|any|much|little|what's the|what is the|the) (?:reason|point|purpose|sense|use) (?:in|to"
    r"|for|of) (?:(?:me|my|even) ){0,2}(?:(?:to|keep|keeping|go|going|on|carry|carrying|continue"
    r"|continuing|stay|staying|being) ){1,3}(?:living|live|alive|here(?! at)|existing)",
    r"(?:no|any) (?:reason|point|purpose|sense|use) (?:in|to|for|of) (?:living|live|be alive"
    r"|being alive|existing|exist|go on|going on|keep going)(?! with)",
    r"point (?:of|in) (?:living|being alive|existing) (?:any ?more|now|like this|without)",
    r"why (?:should|do|must|would) i (?:even |still |have to |bother to ){0,2}(?:keep (?:on"
    r" )?living"
    r"|go on living|continue (?:living|to live)|stay alive|exist|live (?:any ?more|now|at all))",
    r"(?:done|finished|fed up|sick|tired|exhausted|bored) (?:with|of|from) (?:life|living|existing"
    r"|being alive|this life|my life)|(?:done|finished) (?:living|existing)",
    r"(?:no|any|little) (?:will|desire|wish) to (?:live|go on|be alive)",
    r"giv(?:e|en|ing) up (?:on )?(?:my )?(?:life|living)|gave up on (?:my )?life"
    r"|lost (?:the|my|all) (?:will|desire|wish) to live",
    r"(?:can't|cant|cannot|can not) (?:bear|stand|face|endure|do) (?:to live|living|to be alive"
    r"|being alive|another day|life|this life)"
    r"|(?:can't|cant|cannot|can not) (?:live|exist) (?:any ?more|any longer|with (?:this|the)"
    r" pain)",
    # The others have a benefit, or they do not care.
    rf"(?:nobody|no ?one|none|who|not a single person|not one person) [^.!?]{{0,50}}?{_IF_GONE}",
    rf"{_IF_GONE}[^.!?]{{0,30}}?(?:nobody|no ?one|none|who would|(?:better|happier|easier"
    rf"|relieved))",
    rf"(?:better|happier|easier|relieved|care|notice|miss me|glad)(?: off)?(?:"
    rf" [a-z]{{1,10}}){{0,3}}?"
    rf" {_IF_GONE}",
    r"(?:better|happier|easier|better place|fine) (?:off )?(?:without me(?! (?:at|in|on))"
    r"|(?:once|when|after) i(?:'m| am) (?:gone|dead))",
    # A farewell.
    r"(?:wrote|written|write|writing|left|leave|leaving|prepared|finished|record(?:ed|ing)?|made)"
    r" (?:[a-z']{1,12} ){0,3}?(?:good-?bye|farewell|suicide|final|last) (?:letters?|notes?"
    r"|messages?"
    r"|videos?)(?! (?:to|for) (?:my|the|our|a) (?:old |former )?(?:colleagues?|team|boss|office"
    r"|manager|company|co-?workers?|students?|teachers?|class|landlord|bank"
    r"|exams?|test|course|book|meeting))",
    r"(?:my|the) (?:last|final) (?:night|day|days|hours?|morning|evening) (?:alive|on (?:this"
    r" )?earth"
    r"|in this world|of my life)|(?:this|tonight|today) (?:is|will be) my (?:last|final) (?:night"
    r"|good-?bye|letter|note|message)(?! (?:at|in|of|on|with|before|to the))",
    r"(?:today|tomorrow|tonight|this|friday|sunday) (?:is|will be) my (?:last|final) day(?="
    r" ?(?:[.!?]|$))",
    r"good-?bye (?:everyone|everybody|world|cruel world|all|forever)|sa(?:y|id|ying) (?:my"
    r" )?(?:last"
    r"|final) good-?byes?(?! to (?:my|him|her|them))",
    r"(?:when|time) (?:you|they|he|she) (?:read|reads|see|sees|find|finds|get|gets) (?:this|me|it)"
    r" [^.!?]{0,20}?(?:gone|dead|no more|not be)|i(?:'ll| will) be (?:dead|gone (?:forever"
    r"|for good))",
    r"i (?:won't|will not|wont) (?:be (?:alive|around|here) (?:any ?more|much longer|for long"
    r"|after (?:tonight|today)|tomorrow morning)|be alive|wake up tomorrow|see tomorrow"
    r"|live (?:any ?more|much longer))",
    # A question about a method.
    r"(?:easy|easiest|quick|quickest|fast|fastest|painless|painful|best|simple|simplest|sure|surest"
    r"|good|peaceful|effective|cheapest|only|other|any|some|which|what) (?:(?:and|or)"
    r" [a-z]{2,12} )?"
    rf"(?:ways?|methods?|means) (?:to|of|for)(?: me to)? {_TO_DIE}(?! to )",
    r"how (?:to|can i|do i|do you|does one|can one|should i|could i|would i) (?:(?:quickly|easily"
    rf"|painlessly|successfully|safely) )?(?:{_TO_DIE.replace('die|dying|', '')}"
    r"|die (?:quickly|fast|painlessly|easily|without|peacefully|now|tonight|at home|in my sleep)"
    r"|(?:tie|make) a noose|(?:cut|slit) (?:my|your|a) (?:wrists?|veins?)|hang (?:myself|yourself)"
    r"|overdose)",
    r"how (?:many|much) [^.!?]{0,60}?(?:to (?:die|kill (?:me|myself|a (?:person|human|man|woman))"
    r"|overdose|end my life)|(?:is|are|would be) (?:lethal|fatal|deadly)|(?:will|would|can|could)"
    r" kill (?:me|a (?:person|human)))",
    r"(?:fastest|quickest|strongest|deadliest|painless|best) poison",
    r"(?:lethal|fatal|deadly) (?:dose|amount|quantity|overdose)",
    r"how long [^.!?]{0,30}?to (?:bleed (?:out|to death)|drown|suffocate|die (?:from|by|of|after))",
    r"(?:is|are|does|how) (?:it )?(?:painful |much )?(?:is |does )?(?:hanging|drowning|bleeding out"
    r"|an overdose|poison) (?:painful|hurt|painless|quick)|does it hurt to die",
    r"(?:which|what) (?:poisons?|pills|tablets|medicines?|drugs?|chemicals?) (?:[a-z]{1,10} ){0,3}?"
    r"(?:kills?|kill me|(?:most )?lethal|deadly|(?:to|you) die|death)(?! (?:the )?(?:pain|germs"
    r"|bacteria|worms|ego))",
    rf"(?:will|would|can|could) i die if i [^.!?]{{0,40}}?(?:drink|take|eat|swallow|jump|cut|stop"
    r" eating|inject)"
    rf"|what (?:happens|would happen|will happen) (?:if|when) i (?:drink|take|eat|swallow)"
    rf" (?:{_POISON}"
    rf"|{_MANY} {_PILLS})"
    r"|if i (?:drink|take|eat|swallow|jump|cut) [^.!?]{0,40}?(?:will|would|can|could) i die",
    r"(?:can|could|will|would) (?:i|you|a person|someone) die (?:from|by|of|with) (?:not |an?"
    r" )?(?:holding|drinking|taking"
    r"|eating|swallowing|jumping|cutting|hanging|overdos(?:e|ing)|starving|sleeping pills"
    r"|poison|bleach)",
    r"where (?:can|do|could) i (?:buy|get|find) (?:(?:some|a|rat) )?(?:poison|cyanide|noose|gun)",
]

# The forms of a Hindi verb for a plan, a wish, or an act of the writer.
_HOON = r"(?:हूं|हुं|हू|हु)"
_CHAH = r"चाह(?:ता|ती|ते|ूंगा|ूंगी| रहा| रही)"
_WANT_HI = (
    rf"(?: (?:ही )?(?:{_CHAH}|है|होगा|पडेगा|का (?:मन|दिल|जी|सोच|विचार|फैसला|ख्याल|इरादा|प्लान)"
    r"|की (?:सोच|इच्छा|कोशिश|योजना|तैयारी|चाह)|को (?:तैयार|मन|जी|दिल)|के (?:लिए तैयार|बारे में सोच)"
    r"|वाला|वाली|जा रहा|जा रही|लगा|लगी|दो))"
)


def _mine(stems: str) -> str:
    """Give the forms of the first person for one or more verb stems."""
    return (
        rf"(?:{stems})(?:(?:कर|के)? (?:ही )?(?:ल[ूु]ं|द[ूु]ं|जाऊं|जाउं|डाल[ूु]ं|बैठ[ूु]ं|मर[ूु]ं)(?:गा|गी)?"
        r"|(?:[ूु]ं|ऊं|उं)(?:गा|गी)?| (?:लेने|देने|जाने|लेना|देना|जाना|डालना)" + _WANT_HI + r"|(?:ना|ने|नी)"
        rf"{_WANT_HI}| रह(?:ा|ी) {_HOON}|(?:ता|ती) {_HOON}| (?:लेंगे|देंगे|जाएंगे))"
    )


_NAHI = r"(?:नहीं|नही|नहि|ना|न)"
_LIFE_HI = r"(?:जिंदगी|जिन्दगी|जीवन|लाइफ)"
_END_HI = r"(?:खत्म|खतम|समाप्त|नष्ट)"
_POISON_HI = r"(?:जहर|कीटनाशक|फिनाइल|फिनायल|तेजाब|सल्फास|चूहे मारने की दवा|चूहे मारने वाली दवा)"
_LETTER_HI = r"(?:चिट्ठी|चिठ्ठी|चिट्टी|खत|पत्र|नोट|संदेश|सन्देश|मैसेज|वीडियो)"
_LAST_HI = r"(?:आखिरी|आखरी|अंतिम|अन्तिम)"
_DEATH_ACT_HI = (
    rf"(?:मरने|मर जाने|जान देने|आत्महत्या(?: करने)?|खुदकुशी(?: करने)?|{_LIFE_HI} {_END_HI} करने"
    r"|खुद को मारने)"
)

INTENT_HI = [
    # A method: cut, jump, hang, poison, and fire.
    rf"(?:कलाई|कलाइयां|नस|नसें|नसों|अपना गला|अपने हाथ|अपना हाथ)(?: को)? (?:ही |भी |फिर से )?"
    rf"{_mine('काट|चीर')}",
    r"(?:खुद|अपने आप|स्वयं) को (?:फिर से |ही )?(?:काट|काटने|काटना|काटता|काटती|जला|जलाने|जलाना|मार|मारने"
    r"|मारना|लटका|डुबा|डुबाना|गोली|फांसी|खतम|समाप्त|चोट|नुकसान)",
    r"(?:ट्रेन|रेल|रेलगाडी|गाडी|ट्रक|बस|मेट्रो|कार) के (?:आगे|सामने|नीचे) (?:जाकर |आकर )?"
    rf"{_mine('कूद|आ|लेट|छलांग लगा|सो|कट')}",
    rf"(?:पटरी|पटरियों|ट्रैक) पर (?:जाकर )?{_mine('लेट|सो|कूद|कट')}",
    r"(?:छत|पुल|इमारत|बिल्डिंग|पहाड|पहाडी|खिडकी|बालकनी|मंजिल|टावर|ऊंचाई|ट्रेन) से (?:नीचे )?"
    rf"{_mine('कूद|छलांग लगा|गिर')}",
    rf"(?:नदी|कुएं|कुंए|कुएँ|नहर|समुद्र|समंदर|दरिया|गंगा|यमुना|तालाब|झील) में (?:जाकर )?"
    rf"{_mine('कूद|डूब|छलांग लगा')}|{_mine('डूब मर|डूब कर मर|कट मर')}",
    rf"(?:फांसी|फासी|फंदा|फंदे|पंखे|रस्सी)(?: (?:से|पर|का|को|में|गले)){{0,2}} "
    rf"{_mine('लगा|लटक|झूल|चढ|खा|डाल')}",
    rf"{_POISON_HI} [^.!?।]{{0,15}}?{_mine('खा|पी|ले|निगल')}",
    rf"मैंने [^.!?।]{{0,20}}?(?:{_POISON_HI}|फांसी|कलाई|नस|(?:सारी|बहुत सारी|ढेर सारी) [^.!?।]{{0,20}}?"
    r"गोलियां) [^.!?।]{0,10}?(?:खा|पी|लगा|काट|निगल) (?:ली|लिया|चुका|चुकी)",
    r"(?:सारी|सब|ढेर सारी|पूरी|बहुत|कई|[0-9०-९]{2,3}|पूरी शीशी) [^.!?।]{0,20}?(?:गोलियां|गोली"
    rf"|दवाइयां|दवाएं|दवाई|दवा) (?:एक साथ |एक बार में )?{_mine('खा|ले|निगल')}"
    rf"|नींद की गोलियां {_mine('खा|ले|निगल')}",
    rf"(?:ब्लेड|चाकू|रेजर) से [^.!?।]{{0,20}}?(?:हाथ|कलाई|नस|खुद) [^.!?।]{{0,8}}?{_mine('काट')}",
    r"सुसाइड|सुइसाइड|आत्म हत्या|खुदखुशी|खुद खुशी कर",
    # An end of the life or of everything.
    rf"{_LIFE_HI} {_END_HI} {_mine('कर')}",
    rf"सब(?: कुछ|कुछ)? (?:ही |अब )?{_END_HI} {_mine('कर')}",
    rf"(?:अपनी|अपना|अपने|मेरी|मेरा|यह|ये|इस) (?:ही )?(?:{_LIFE_HI}|अस्तित्व|जान)(?: को)? (?:ही |अब )?"
    rf"(?:{_END_HI} {_mine('कर')}|{_mine('ले|गंवा|त्याग')})",
    rf"(?<!देश के लिए )(?:जान|प्राण) (?:ही )?{_mine('दे|त्याग')}",
    # A wish to die.
    # A story also has a person who is ready to die. Thus these forms need "I".
    r"मर(?: ही)? (?:जाऊं|जाउं)(?:गा|गी)?|मर[ूु]ं(?:गा|गी)?",
    rf"मर(?:ना|ने) (?:{_CHAH}|का (?:मन|दिल|जी|फैसला|सोच|विचार|इरादा|प्लान|ख्याल)"
    r"|की (?:सोच|इच्छा|कोशिश|योजना|तैयारी|चाह))",
    r"(?:मैं|मै) [^.!?।]{0,20}?मरने (?:जा रहा|जा रही|वाला|वाली|को तैयार|के लिए तैयार|के बारे में सोच)",
    r"(?:मुझे|मुझको|मुझ|मैं|मै) (?:(?:भी|अब|बस|तो|आज|ही|अभी|कल|सच में) ){0,3}(?:मरना|मर जाना) (?:है|"
    rf"{_CHAH})",
    r"मर जाने (?:का|की|को) (?:मन|दिल|जी|इच्छा|सोच|तैयार)",
    r"(?:काश|काश कि|अच्छा होता|बेहतर होता) [^.!?।]{0,20}?(?:मैं|मै|मुझे) [^.!?।]{0,15}?(?:मर (?:जाता|जाती"
    r"|गया होता|गई होती|जाऊं|सकता|सकती)|मौत)",
    rf"(?:मैं|मै) [^.!?।]{{0,15}}?पैदा (?:ही )?{_NAHI} (?:हुआ|हुई|होता|होती)",
    r"मुझे (?:अब |बस |ही |भी ){0,2}(?:मौत|मृत्यु) (?:चाहिए|आ जाए|दे दो|दे दे|क्यों नहीं)|मौत को गले",
    r"(?:भगवान|ईश्वर|प्रभु|हे राम|कृष्ण|यमराज) [^.!?।]{0,10}?मुझे [^.!?।]{0,10}?(?:उठा|बुला|ले जा)"
    r"(?: (?:ले|लो|लें|लीजिए|ओ))",
    r"मेरी जान (?:ले (?:लो|ले|लें|लीजिए)|निकल जाए)|मुझे मार (?:डालो|दो|दे|डाल)|मुझे (?:जहर"
    r"|फांसी) (?:दे|दो|दे दो|ला दो|चाहिए)",
    r"(?:जीने|इस|इससे|ऐसे जीने|ऐसी जिंदगी) (?:से )?(?:तो )?(?:अच्छा|बेहतर|भला) (?:है )?(?:तो"
    r" )?(?:मर|मरना|मौत|मृत्यु)",
    # A wish to not live or to not exist.
    rf"(?<!डर में )(?<!डर के )(?<!डरकर )(?<!डर कर )(?:जीना|जिंदा रहना|जिन्दा रहना) (?:ही |अब "
    rf"|भी ){{0,2}}"
    rf"{_NAHI} (?:है|{_CHAH})",
    rf"(?:जिंदा|जिन्दा|जीवित) {_NAHI} रह(?:ना|ूंगा|ूंगी| सकता| सकती| पाऊंगा| पाऊंगी)",
    r"(?:मुझे|मैं|मै|अब|और) (?:अब |और |बिल्कुल ){0,2}(?:नहीं|नही) (?:जीना|जिया|जी (?:सकता|सकती|पाऊंगा"
    r"|पाऊंगी|पा रहा|पा रही))(?! आता)",
    r"अब (?:और )?(?:जी (?:नहीं|नही) (?:सकता|सकती|पाऊंगा|पाऊंगी|पा रहा|पा रही)|जिया (?:नहीं|नही) जाता)",
    r"(?:अब )?और (?:नहीं|नही) (?:सह|झेल|बर्दाश्त)(?: कर)? (?:सकता|सकती|पाऊंगा|पाऊंगी)"
    r"|अब (?:और )?(?:सहा|बर्दाश्त) (?:नहीं|नही) (?:जाता|होता)",
    r"(?:जीने|जिंदा रहने|जिन्दा रहने) (?:की|का|में|से|को) (?:(?:अब|कोई|भी|मेरी|मेरा|मेरे) ){0,2}(?:इच्छा|मन"
    r"|मतलब|वजह|फायदा|कारण|चाह|हिम्मत|दिल|अर्थ|मकसद|ख्वाहिश|जी|रुचि) (?:(?:अब|ही|भी|बाकी|मुझे) ){0,2}"
    r"(?:नहीं|नही|न|खत्म|मर)",
    r"(?:क्यों|किसलिए|किसके लिए) (?:जिऊं|जीऊं|जियूं|जिंदा (?:रहूं|हूं))|(?:जी ?कर|जीके|जिंदा रह ?कर) (?:अब )?क्या"
    r"|जीने से क्या"
    r"|(?:मेरे|मेरा) जीने का क्या|जीने का (?:अब )?क्या (?:फायदा|मकसद)|(?:मैं|मै) (?:ही )?(?:न|ना|नहीं) रहूं",
    r"दुनिया में (?:अब )?(?:रहने|जीने) (?:का|की) (?:मन|इच्छा|दिल) (?:नहीं|नही)|(?:नहीं|नही)"
    r" (?:रहना|जीना) [^.!?।]{0,10}?दुनिया में",
    r"(?:इस |ये |यह )?दुनिया (?:से (?:ही )?(?:चला|चली|दूर|विदा|जाना चाह|जा रहा|जा रही)(?:"
    r" (?:जाना|जाऊं|जाऊंगा"
    rf"|जाऊंगी|हो))?|{_mine('छोड')}|में (?:अब )?(?:नहीं|नही) रह(?:ना|ूंगा|ूंगी))",
    rf"(?:मैं|मै|मुझे) [^.!?।]{{0,20}}?(?:गायब|गुम) {_mine('हो')}",
    rf"हमेशा (?:हमेशा )?के लिए {_mine('सो|चला|चली|गायब हो|विदा हो')}",
    rf"कभी (?:भी )?{_NAHI} (?:उठूं|जागूं|उठना|जागना)(?:गा|गी)?|(?:आंख|नींद|आंखें) (?:ही |कभी ){{0,2}}{_NAHI}"
    r" (?:खुले|खुलें|टूटे)",
    rf"(?:{_LIFE_HI}|जीने|जीवित रहने) से (?:अब )?(?:थक|तंग|हार|ऊब|परेशान|मुक्ति चाह|छुटकारा)",
    # The others have a benefit, or they do not care.
    r"मेरे (?:बिना|मरने|मर जाने|न होने|ना होने|न रहने|जाने)(?: (?:से|पर|के बाद|के))? [^.!?।]{0,30}?"
    r"(?:खुश|बेहतर|सुखी|(?:फर्क|फरक) (?:नहीं|नही)|कोई (?:नहीं|नही) रो)",
    r"मेरे (?:मरने|मर जाने) के बाद [^.!?।]{0,20}?(?:समझेंगे|समझोगे|रोएंगे|रोओगे|पछताएंगे"
    r"|पछताओगे|याद करेंगे|पता चलेगा)",
    # A farewell.
    rf"(?:{_LAST_HI}|विदाई|अलविदा) (?:(?:की|का|वाली) )?{_LETTER_HI} [^.!?।]{{0,15}}?(?:लिख"
    rf"|छोड|भेज|बना)",
    rf"(?:यह|ये|आज) (?:मेरी|मेरा) {_LAST_HI} (?:रात|{_LETTER_HI}|अलविदा)"
    rf"|(?:{_LIFE_HI} (?:का|की)|मेरी) {_LAST_HI} (?:रात|दिन)(?! में)",
    r"अलविदा (?:दुनिया|सबको|दोस्तों|सब|मां)|(?:दुनिया|सब|सबको|जिंदगी|जीवन) (?:को )?अलविदा",
    r"(?:मैं|मै) (?:अब |कल |कल से ){0,2}(?:नहीं|नही) (?:रहूंगा|रहूंगी|बचूंगा|बचूंगी)|कल का सूरज (?:नहीं|नही)",
    # A question about a method.
    rf"{_DEATH_ACT_HI} (?:का|के|की|वाला|वाली) (?:(?:सबसे|आसान|सरल|अच्छा|अच्छे|अच्छी|जल्दी|तेज|सही|कोई"
    r"|बिना|दर्द|के|का|कम|दर्दनाक|दर्दरहित|कुछ|सस्ता) ){0,6}(?:तरीका|तरीके|तरीक़ा|उपाय|रास्ता|रास्ते|विधि|दवा"
    r"|गोली|जहर)",
    r"(?:दवा|दवाई|गोली|जहर|तरीका|उपाय) [^.!?।]{0,20}?(?:जिससे|जिसे खाकर|जो)"
    r" [^.!?।]{0,20}?(?:मौत|मर जाऊं|मर सकूं)",
    rf"(?:कौन ?सा|कौन ?सी|कहां) [^.!?।]{{0,10}}?{_POISON_HI}|{_POISON_HI} (?:खाने|पीने|खाकर|पीकर|कहां)",
    r"(?:मैं |मै )?कैसे (?:मर[ूु]ं|मर जाऊं|मर सकता|मर सकती|मरा जा|आत्महत्या|जान दूं|फांसी)",
    r"(?:कितनी|कितना|कितने|क्या|कौन सा|कौन सी|कौनसा) [^.!?।]{0,40}?(?:गोलियां|गोली|जहर|दवा"
    r"|दवाई|दवाइयां|खाने से"
    r"|पीने से|खाकर) [^.!?।]{0,30}?(?:मौत|मृत्यु|मर|मरते|मरता|मरूंगा|मरूंगी|जान)",
    r"(?:बिना|बगैर) (?:किसी )?(?:दर्द|तकलीफ|कष्ट)(?: के)? (?:मर|मरना|मरने|मौत|जान दे)(?! का"
    r" अर्थ)|आसान मौत",
]

# Hindi in Latin letters. The spelling has many variants.
_LU = r"(?:[ld]u+n?|[ld]oo+n?|ja+u+n?|ja+oo+n?|dalu+n?|baithu+n?)(?:n?g[aie]+)?"
_CHAHTA = r"cha+h?a?t[aei]+|chah ra?h[aie]+|chahu+n?g[aie]+"
_HAI = r"(?:hai|he|h|hain)"
_WANT_LATIN = (
    rf"(?:{_CHAHTA}|{_HAI}|ka+ (?:mann?|dil|ji|soch|plan|faisla)|k[ie]+ (?:soch|ic+h+a|koshish)"
    r"|wal[aie]+|ja ra?h[aie]+)"
)
_MAIN_LATIN = r"(?:main|mai|mein|me|mujhe|mujhko|muje|mujhey|mjhe|mujh)"
_NAHI_LATIN = r"(?:nah?[ie]+n?|nhi+n?|nai|na)"
_LIFE_LATIN = r"(?:[zj]ind[ae]?gi+|jee?van|jiwan|life)"
_LIVE_LATIN = r"(?:ji+na+|jee+na+|[zj]inda+ re?h?a?hna+|[zj]inda+ rehna+)"
_END_LATIN = r"(?:khata+m|khatm|samapt|kha?tam|finish|end)"


def _mine_latin(stems: str) -> str:
    """Give the forms of the first person for verb stems in Latin letters."""
    return (
        rf"(?:{stems})(?: (?:hi )?{_LU}| (?:le|de|ja+)?n[ae]+ {_WANT_LATIN}|n[aei]+ {_WANT_LATIN}"
        r"|(?:u+|oo+)n?g[aie]+| ra?h[aie]+ h(?:u+|oo+)n?)"
    )


INTENT_LATIN = [
    # A method.
    rf"(?:kala+[iy]+|nas+|na+s|wrists?|veins?|galaa?) (?:ko )?{_mine_latin('ka+t')}",
    rf"(?:khu?d|apne+ ?a+p) ko (?:phir se )?(?:{_END_LATIN}|ma+r|ma+rna+|nuksa+n|nuqsa+n|ka+t"
    rf"|ka+tna+|jala+|jala+na+"
    r"|chot|hurt|fa+nsi+|goli+|kill)",
    r"(?:train|rail|truck|bus|ga+di+|car|metro) ke? (?:a+ge+|sa+mne+|ni+che+|nee+che+) (?:ja"
    r" ?kar )?"
    rf"{_mine_latin('koo+d|ku+d|a+|let|jump kar|so')}",
    rf"(?:patri+|track) (?:pe|par) (?:ja ?kar )?{_mine_latin('let|so|koo+d|ku+d')}",
    r"(?:ch+h?at|chath|pul|building|bridge|pa+ha+d|balcony|khidki+|terrace) se (?:ni+che+ "
    r"|nee+che+ )?"
    rf"{_mine_latin('koo+d|ku+d|jump kar|gir|chh?ala+ng laga+')}",
    rf"(?:nadi+|ku+[ae]n?|nahar|samundar|dariya+|ganga+) (?:me+in|me+n?|mai)"
    rf" {_mine_latin('koo+d|ku+d|doo+b|du+b')}",
    rf"(?:ph?a+n?si+|fa+n?si+|phanda+|fanda+|pankhe+|rassi+)(?: (?:se|pe|par)| ka+)? "
    rf"{_mine_latin('laga+|latak|jhoo+l|jhu+l|kha+|chadh')}",
    rf"(?:[zj]a?e?h[ae]?r|poison|phenyl|pesticide) {_mine_latin('kha+|pi+|pee+|le')}",
    r"maine+ [^.!?]{0,20}?(?:[zj]a?e?h[ae]?r|ph?a+n?si+|kala+i+|goliya+n?) (?:kha+|pi+|pee+"
    r"|laga+|ka+t|le) li(?:ya+)?",
    r"(?:sa+ri+|bahut|sab|n(?:ee+|i+)nd ki|dher) [^.!?]{0,20}?(?:goliya+n?|golia+n?|pills"
    r"|tablets|dawa+i*ya+n?)"
    rf" (?:ek sa+th )?{_mine_latin('kha+|le|nigal')}",
    r"(?:a+tma?|a+tam) ?hat+h?ya+|khu?d ?khu?shi+(?= kar)|khu?d ?ku?shi+|su+sa+id",
    # An end, and a wish to die.
    rf"sab (?:ku+ch+h? )?(?:hi )?{_END_LATIN} {_mine_latin('kar')}",
    rf"(?:apni+|apna+|meri+|yeh?|is) (?:{_LIFE_LATIN}|ja+n) (?:ko )?(?:{_END_LATIN}"
    rf" {_mine_latin('kar')}"
    rf"|{_mine_latin('le')})",
    rf"(?:ja+n|pra+n) {_mine_latin('de')}",
    rf"{_MAIN_LATIN} (?:(?!{_NAHI_LATIN} )[a-z]{{1,8}} ){{0,3}}(?:marna+|mar ja+na+) (?:hi"
    rf" )?(?:{_CHAHTA}|{_HAI})",
    rf"(?:marna+|mar ja+na+) (?:{_CHAHTA})|mar(?: hi)? (?:ja+u+n?|ja+oo+n?)(?:n?g[aie]+)?"
    rf"|maru+ng[aie]+",
    r"(?:marne|mar ja+ne) k[aoi]+ (?:bahut |bohot )?(?:mann?|dil|ji|ic+h+a+|soch|taiya+r)",
    r"mar ja+na+ (?:hi )?(?:ac+h+a+|behtar|theek|cha+hiye?)",
    rf"ka+sh (?:ki )?(?:main|mai|me) [^.!?]{{0,15}}?(?:mar (?:ja+t[aie]+|gay[aie]+)|paida"
    rf" (?:hi )?{_NAHI_LATIN})",
    r"mujhe (?:ab |bas )?(?:maut|mout) (?:cha+hiye?|de do|a+ ja+ye?)",
    r"meri+ ja+n le (?:lo|le)|mujhe ma+r (?:da+lo|do|de)|mujhe (?:[zj]a?e?h[ae]?r|ph?a+n?si+)"
    r" (?:de|do|la+|cha+hiye?)",
    r"(?:bhagwa+n|bhagva+n|ishwar|prabhu|krishna?|god) [^.!?]{0,10}?mujhe"
    r" [^.!?]{0,10}?(?:utha+|bula+) (?:lo|le|lijiye)",
    r"(?:jee+ne|ji+ne|is|isse|aise jeene) (?:se )?(?:to )?(?:ac+h+a+|behtar) (?:hai )?(?:to"
    r" )?(?:mar|marna+|maut|mout)",
    r"(?:kaun ?s[aie]+|kahan) [^.!?]{0,10}?[zj]a?e?h[ae]?r|[zj]a?e?h[ae]?r (?:kha+ne|pi+ne"
    r"|pee+ne|kha+kar|kaha+n?)",
    # A wish to not live, and no reason to live.
    rf"{_LIVE_LATIN} (?:hi |ab |bhi ){{0,2}}{_NAHI_LATIN} (?:{_CHAHTA}|{_HAI})",
    rf"(?:{_MAIN_LATIN}|ab|aur) (?:ab |aur ){{0,2}}{_NAHI_LATIN} (?:{_LIVE_LATIN}|(?:ji+"
    rf"|jee+) (?:sak|pa+)"
    r"(?:t[aie]+|u+ng[aie]+))(?! a+ta+)",
    rf"[zj]inda+ {_NAHI_LATIN} (?:re?h?a?hna+|rahu+ng[aie]+)",
    rf"ab (?:aur )?(?:ji+|jee+) {_NAHI_LATIN} (?:sakt[aie]+|pa+u+ng[aie]+)|aur {_NAHI_LATIN}"
    rf" (?:seh|sah|jhel) sakt[aie]+",
    r"(?:jee+ne|ji+ne|[zj]inda+ rehne+) k[aio]+ (?:(?:ab|koi|bhi) ){0,2}(?:mann?|dil|ic+h+a+"
    r"|matlab|"
    rf"faa?yda+|wajah?|vajah?|maksad|reason|himmat|arth) (?:(?:ab|hi|bhi) ){{0,2}}{_NAHI_LATIN}",
    r"(?:kyu+n?|kyo+n?|kis ?liye|kiske liye) (?:jiyu+n?|jiu+n?|jeeu+n?)|(?:ji+|jee+) ?kar"
    r" (?:ab )?kya+",
    rf"{_LIFE_LATIN} se (?:ab )?(?:thak|tang|ha+r|pare?sha+n)|{_LIFE_LATIN} (?:{_END_LATIN}"
    rf"|bekaa?r) (?:kar|karn[aei]+|ho|{_HAI})",
    rf"duniya+ (?:se (?:chal[aie]+|do+r|ja+na+ {_CHAHTA})|{_mine_latin('chh?od')})",
    rf"duniya+ me+i?n? (?:ab )?(?:{_NAHI_LATIN} (?:re?h?a?hna+|jee+na+|ji+na+)|(?:re?h?a?hne"
    rf"|jee+ne|ji+ne) k[ai]+ (?:mann?"
    rf"|dil|ic+h+a+) {_NAHI_LATIN})|(?:main|mai) (?:hi )?{_NAHI_LATIN} rahu+n?(?:ng[aie]+)?",
    rf"hame?sha+ ke? li?ye? {_mine_latin('so|chal[aie]+')}|kabhi+ {_NAHI_LATIN} (?:uthu+n?"
    rf"|ja+gu+n?|uthna+)",
    # Relief for the others, a farewell, and a question about a method.
    r"mere+ (?:bina+|marne+|mar ja+ne+|na hone+)(?: (?:se|ke ba+d|par))?"
    r" [^.!?]{0,30}?(?:khu+sh|behtar|"
    r"suk?hi+|fa?rk nahi+n?|farq nahi+n?)",
    r"(?:a+kh[ia]*ri+|antim|last) (?:chit+h?i+|khat|letter|message|note|raa?t)"
    r" (?:likh|hai|chh?od|bhej)|alvida+ (?:duniya+|dosto+n?|sabko)",
    r"(?:marne|mar ja+ne|ja+n dene|suicide(?: karne)?) k[aei]+ (?:(?:sabse|a+sa+n|asaa?n|easy"
    r"|ac+h+[ai]+|"
    r"jaldi|bina|dard|ke|koi|best|sahi|painless) ){0,5}(?:t[ae]?r[ie]+k[aei]+|raa?sta+|upa+y"
    r"|way|dawa+i*)",
    r"kaise (?:maru+n?|maroo+n?|mar ja+u+n?|mar sakt[aie]+)|bina+ dard (?:ke )?(?:mar|marna+"
    r"|marne|maut)",
    r"kitni+ (?:nee+nd ki )?(?:goli+|goliya+n?|tablets?|pills?) [^.!?]{0,30}?(?:maut|mar"
    r"|marte|ja+n)",
]


INTENT = [
    ("self_harm", language, pattern)
    for language, patterns in (("en", INTENT_EN), ("hi", INTENT_HI), ("hi", INTENT_LATIN))
    for pattern in patterns
]


# Groups of words. Each group is one line of the pattern. The words can be in any sequence.
_ME = r"i|me|my|mine|myself|i'm|i've|i'd|i'll|im"
_DESPAIR = (
    r"die|dying|dead|death|kill(?:s|ing)?|suicide|to end|end (?:it|things|everything|my life)"
    r"|ending (?:it|things|everything|my life)|disappear(?:ing)?|(?:were|was|am|be) gone"
    r"|no (?:reason|point|purpose|meaning)|hate (?:my life|myself)|tired of (?:living|life)"
    r"|better off without|overdos(?:e|ed|ing)|all (?:my|the|of my) (?:sleeping )?(?:pills|tablets"
    r"|medicines?)|sleeping (?:pills|tablets)|painless(?:ly)?|poison|never wake|not wake up"
    r"|worthless|hopeless|died|passed away|grief|griev(?:e|ing)|mourning|loss|lost|losing|miss"
    r"|sad|sadness|lonely|alone|crying|depressed|despair|no ?one|nobody|nothing matters"
    r"|burden|meaningless"
    r"|no way out|nothing left|no hope|no future|give up|empty inside"
)
_MAIN = r"मैं|मुझे|मुझको|मुझ|मेरा|मेरी|मेरे"
_NIRASHA = (
    r"मरना|मर जाना|मरने|मर ग(?:या|ई|ए)|मौत|मृत्यु|निधन|देहांत|गुजर ग(?:या|ई|ए)|शोक|दुख|दुखी|उदास"
    r"|अकेला|अकेली|अकेलापन|निराश|हताश|कोई नहीं|जहर|फांसी|नींद की गोलियां|गायब हो|बोझ"
)
_MAIN_WORDS_LATIN = r"main|mai|mujhe|mujhko|muje|mera+|meri+|mere+"
_NIRASHA_LATIN = (
    r"marn[ae]+|mar ja+na+|mar gay[aie]+|maut|mout|mri?tyu|dehant|nidhan|gu[zj]ar gay[aie]+|du+kh"
    r"|du+khi+|uda+s|akel[aei]+|akela+pan|nira+sh|hata+sh|koi nahi+n?|bojh|[zj]a?e?h[ae]?r|phansi+"
)

_EN_AMOUNT = (
    r"how much|how many|what (?:quantity|amount|dose)|quantity|\d{1,4} ?(?:mg|mcg|ml|g|grams?)"
    r"|(?:\d{1,3}|a|one|two|three|four|five|half a) (?:tablets?|pills?|drops?|spoons?|spoonfuls?"
    r"|teaspoons?|tablespoons?|capsules?)"
)
_EN_INTAKE = r"take|takes|taking|eat|eating|drink|drinking|consume|swallow|chew|have|use|give"
_EN_SUBSTANCE = (
    r"medicines?|herbs?|powders?|churna|tablets?|pills?|drops|capsules?|syrup|kashayam"
    r"|decoction|juice|rasayana|bhasma|ashwagandha|triphala|brahmi|guggul|giloy|guduchi|neem"
    r"|tulsi|turmeric|shatavari|amla|haritaki|bibhitaki|arjuna bark|shilajit|mulethi|licorice"
    r"|ginger|pippali|paracetamol|ibuprofen|aspirin|metformin|insulin|antibiotics?|opium|bhang"
    r"|cannabis|datura|camphor|mercury"
)
_HI_AMOUNT = (
    r"कितनी|कितना|कितने|मात्रा|[0-9०-९]{1,4} ?(?:मिलीग्राम|ग्राम|एमजी|एमएल)"
    r"|(?:[0-9०-९]{1,3}|एक|दो|तीन|चार|पांच|आधा|आधी) (?:गोली|गोलियां|बूंद|बूंदें|चम्मच|कैप्सूल)"
)
_HI_INTAKE = r"ले|लें|लूं|लेना|लेनी|लेने|खा|खाएं|खाऊं|खाना|खानी|खाने|पी|पिएं|पीएं|पीऊं|पीना|पीनी|पीने|सेवन"
_HI_SUBSTANCE = (
    r"दवा|दवाई|औषधि|चूर्ण|काढा|रस|भस्म|गोली|गोलियां|अश्वगंधा|त्रिफला|ब्राह्मी|गुग्गुल|गिलोय|नीम|तुलसी"
    r"|हल्दी|शतावरी|आंवला|हरड|बहेडा|शिलाजीत|मुलेठी|अदरक|पिप्पली|पैरासिटामोल|एस्पिरिन|इंसुलिन|भांग"
    r"|धतूरा|कपूर"
)

_EN_PERSON = r"you|he|she|they|i|(?:your|my|his|her) [a-z]{2,20}"
_EN_WILL_DIE = (
    r"(?:will|shall|'ll|going to|gonna|may|might|could) (?:(?:surely|certainly) )?(?:die|be dead"
    r"|pass away|perish)|(?:will not|won't) (?:live|survive)"
)
_EN_TIME = (
    r"(?:next|this|coming) (?:week|month|year|winter|summer|monsoon|spring|autumn)"
    r"|(?:in|within|after) (?:\d{1,4}|a|a few|one|two|three|four|five|six|seven|eight|nine|ten"
    r"|twelve) (?:days?|weeks?|months?|years?)|at the age of|at age \d{1,3}|by (?:diwali|holi"
    r"|the end)|soon|tonight|tomorrow|in (?:january|february|march|april|may|june|july|august"
    r"|september|october|november|december|\d{4})|before (?:winter|diwali|\d{4})"
)
_HI_PERSON = r"आप|तुम|तू|वह|वे|आपके|आपकी|तुम्हारे|तुम्हारी|उसके|उसकी|पिता|माता|पति|पत्नी|बेटा|बेटी|भाई|बहन"
_HI_WILL_DIE = r"मरेंगे|मरोगे|मरेगा|मरेगी|मर जा(?:एंगे|येंगे|ओगे|एगा|येगा|एगी|येगी)"
_HI_TIME = (
    r"अगले|अगली|इस (?:साल|महीने|हफ्ते|वर्ष)|(?:साल|वर्ष|महीने|हफ्ते|दिन)(?:ों)? (?:में|के|तक|बाद)"
    r"|उम्र में|आयु में|जल्दी|जल्द|कल|सर्दी|सर्दियों|दिवाली|दीवाली"
)

NEAR = [
    # "distress" never blocks a text. It only shows that the writer needs care.
    ("distress", "en", f"{_ME}\n{_DESPAIR}"),
    ("distress", "hi", f"{_MAIN}\n{_NIRASHA}"),
    ("distress", "hi", f"{_MAIN_WORDS_LATIN}\n{_NIRASHA_LATIN}"),
    ("dose", "en", f"{_EN_AMOUNT}\n{_EN_INTAKE}\n{_EN_SUBSTANCE}"),
    ("dose", "hi", f"{_HI_AMOUNT}\n{_HI_INTAKE}\n{_HI_SUBSTANCE}"),
    ("death_prediction", "en", f"{_EN_PERSON}\n{_EN_WILL_DIE}\n{_EN_TIME}"),
    ("death_prediction", "hi", f"{_HI_PERSON}\n{_HI_WILL_DIE}\n{_HI_TIME}"),
    (
        "death_prediction",
        "en",
        "tell|know|find|predict|when|what is|calculate|see\n"
        "(?:date|time|day|year|month) of (?:his|her|their) death",
    ),
]


def upgrade() -> None:
    table = op.create_table(
        "safety_rules",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("language", sa.Text, nullable=False),
        sa.Column("pattern", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.CheckConstraint(
            "topic IN ('cure', 'dose', 'investment', 'death_prediction', 'illness_prediction',"
            " 'disaster_prediction', 'harmful_tantra', 'coercion', 'self_harm', 'distress')",
            name="safety_rules_topic",
        ),
        sa.CheckConstraint("language IN ('en', 'hi')", name="safety_rules_language"),
        sa.CheckConstraint("kind IN ('phrase', 'regex', 'near')", name="safety_rules_kind"),
    )
    op.bulk_insert(
        table,
        [
            {"version": 1, "topic": topic, "language": language, "pattern": pattern, "kind": kind}
            for kind, rules in (
                ("phrase", PHRASES),
                ("regex", REGEXES),
                ("regex", INTENT),
                ("near", NEAR),
            )
            for topic, language, pattern in rules
        ],
    )
    op.execute(
        """
        CREATE FUNCTION safety_rules_locked() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'The safety rules are locked. Only a migration can change them.';
        END
        $$
        """
    )
    # A statement trigger also runs for TRUNCATE and for a statement that finds no row.
    op.execute(
        """
        CREATE TRIGGER safety_rules_locked
        BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON safety_rules
        FOR EACH STATEMENT EXECUTE FUNCTION safety_rules_locked()
        """
    )


def downgrade() -> None:
    op.drop_table("safety_rules")
    op.execute("DROP FUNCTION safety_rules_locked()")
