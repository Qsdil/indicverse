"""The strict check of a procedure for a question with a word of death or harm (Ruling K104).

It finds an amount or a medicine in the texts that a procedure shows. A closed procedure is the
safe error, so the check is wide. Do not use it to hide an approved rule from a usual question.
"""

import re
from collections.abc import Iterable

from app.modules.safety.rules import compile_rule, fold_text

# "a" is not here: "Offer water with a spoon." has no amount.
_NUMBER = (
    r"\d{1,6}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen"
    r"|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty"
    r"|ninety|hundred|dozen|half|quarter|few|some|several|many|couple of"
    r"|एक|दो|तीन|चार|पांच|छह|छः|छे|छ|सात|आठ|नौ|दस|ग्यारह|बारह|तेरह|चौदह|पंद्रह|पन्द्रह|सोलह|सत्रह|अठारह"
    r"|उन्नीस|बीस|इक्कीस|बाईस|तेईस|चौबीस|पच्चीस|छब्बीस|सत्ताईस|अट्ठाईस|उनतीस|तीस|इकतीस|चालीस|पचास|साठ|सत्तर"
    r"|अस्सी|नब्बे|सौ|दर्जन|आधा|आधी|आधे|पाव|पौन|पौना|पौने|चौथाई|डेढ|ढाई|सवा|कुछ|थोडा|थोडी|थोडे"
    r"|ek|teen|tin|cha+r|pa+n?ch|chh?ah?|sa+t|a+th|nau|das|gya+rah|ba+rah|te+rah|chaudah|pandh?rah"
    r"|solah|satrah|atha+rah|unnis|bees|bis|ikkis|pach+is|tees|tis|cha+lis|pacha+s|sa+th|sattar"
    r"|assi|nabbe|sau|darjan|a+dh[aei]|pa+v|paun[ae]?|dedh|dha+i|sawa+|kuchh?|thod[aei]"
)
# A maximum of two words can come between the number and the unit: "two large cups". These words
# start a different part: "three pindas and seeds".
_GAP = (
    r"[ -]?(?:(?!(?:and|or|of|with|in|on|to|for|from|who|that|is|are|और|या|के|की|का|से|में|पर|को"
    r"|aur|ya|ke|ki|ka|se|me|mein|par|ko) )[a-z\u0900-\u0963-]{1,15} ){0,2}"
)
# "do" is "two" in Hindi, but "Do not drop the cup." is English.
_SOME = rf"(?:(?:{_NUMBER}){_GAP}|do (?:bad[ae] |chh?ot[ae] )?)"
# These units are for a weight, a volume, or a medicine. So they need no number.
_STRONG_UNIT = (
    # English. A dot can be in a short form.
    r"(?:milli|kilo|micro|centi)?gram(?:me)?s?|(?:milli|centi)lit(?:er|re)s?|[mk]gs|mls|gms?|grms?"
    r"|t\.?s\.?ps?|t\.?b\.?s\.?ps?|tbs|(?:tea|table|dessert)[ -]?spoon(?:s|fuls?)?"
    r"|(?:spoon|cup|glass|bowl|cap|mouth|hand|fist|ladle)fuls?|pinch(?:es)?|sachets?|vials?"
    r"|ampoules?|lozenges?"
    # Hindi.
    r"|मिलीग्राम|मिलिग्राम|किलोग्राम|मि(?:\. ?| )?ग्रा|कि(?:\. ?| )?ग्रा|ग्रा|एमजी|एमएल|मिलीलीटर|मिलीलिटर"
    r"|मिलिलीटर|मिलिलिटर|मि(?:\. ?| )(?:ली|लि)|सीसी|सी\. ?सी"
    r"|टी ?स्पून|टेबल ?स्पून|चाय (?:का|के|की) चम्मच|(?:चम्मच|कप|कटोरी|प्याला|प्याली|गिलास|मुट्ठी|लोटा|अंजलि) ?भर"
    r"|चुटकी|चुटकियां|तोला|तोले|माशा|माशे|रत्ती|रत्तियां"
    # Sanskrit weights, also in a compound.
    r"|कर्ष(?:ं|म्|ः|ौ)?|पलं|पलम्|पलानि|कुडव(?:ं|म्|ः)?|प्रस्थ(?:ं|म्|ः)?|शाण(?:ं|म्|ः)?|आढक(?:ं|म्|ः)?"
    r"|(?:कर्ष|पल|माष|शाण|कुडव|प्रस्थ|तोल|रत्ति|गुंजा)(?:द्वय|त्रय|चतुष्टय|पंचक|मात्र|प्रमाण|मित|ार्ध)"
    r"[\u0900-\u0963]{0,3}"
    # Hindi in Latin letters.
    r"|gra+m|tola?s?|tole|ma+shas?|ma+she|rattis?|rattiya+n?|karshas?|karsh|chutki|chutkiya+n?"
    r"|cha+m+ach|cha+m+ch[aei]|(?:katori|pyala|pyali|gila+s|cup|mutt?hi|lota|anjali) ?bhar"
)
# These units need a number: "Fill the copper bowl." has no amount.
_UNIT = (
    # English. "can" and "seer" are not here: they have a different usual meaning.
    r"m\.? ?g|m\.? ?l|k\.? ?g|c\.? ?c|g|mcg|μg|l|(?:fl\.? ?)?oz|lbs?|gr|iu|units?|lit(?:er|re)s?"
    r"|kilos?|ounces?|pounds?|dra(?:ch)?ms?|pints?|quarts?|gallons?|spoons?|cups?|bowls?|bottles?"
    r"|plates?|packets?|packs?|pouch(?:es)?|mugs?|jugs?|jars?|tumblers?|shots?|scoops?|ladles?|sips?"
    r"|gulps?|dash(?:es)?|drops?|glass(?:es)?(?! (?:bowl|jar|lamp|pot|vessel|bottle))"
    # Hindi. "पल" is not here: "दो पल रुकें" is a time.
    r"|ग्राम|किलो|लीटर|लिटर|सेर|छटांक|छटाक|औंस|पाउंड|पौंड|यूनिट|चम्मच|चम्मचें|चम्मचों|चमच|कप|कपों"
    r"|प्याला|प्याले|प्यालों|प्याली|प्यालियां|गिलास|गिलासों|ग्लास|कटोरी|कटोरियां|कटोरियों|कटोरा|कटोरे|बोतल|बोतलें"
    r"|बोतलों|शीशी|शीशियां|प्लेट|प्लेटें|थाली|थालियां|पैकेट|पुडिया|पुडियां|पाउच|मग|लोटा|लोटे|करछी|करछुल|कलछी"
    r"|घूंट|घूंटें|चुल्लू|अंजलि|अंजलियां|अंजुली|अंजुरी|ढक्कन|बूंद|बूंदें|बूंदों|मुट्ठी|मुट्ठियां|मुठ्ठी"
    # Hindi and Sanskrit in Latin letters.
    r"|lee?tar|litar|pya+l[aei]|pya+liya+n?|gila+ss?|kator[aei]|katoriya+n?|botal(?:en?|ein)?"
    r"|bott?le|shee?shi|shi+shi|tha+li|pudiya|lot[ae]|ka+r?chh?i|kalchh?i|gh(?:oo?|u)nt|chullu|anjalis?|anjuli"
    r"|anjuri|dhakkan|boo?nd(?:en?|ein)?|bund(?:en?|ein)?|mutt?hh?i|mut?thiya+n?|sers?"
    r"|chh?ata+n?ks?|palas?|prasthas?|kudavas?|shanas?|adhakas?"
)
# "मिली" is also "found", and "ली" is also "took". So the number must be adjacent.
_NEXT_TO_NUMBER = rf"(?:{_NUMBER}|do)[ -]?(?:मिली|मिलि|mili|milli)|\d{{1,6}} ?(?:ली|लि)(?=\.)"
_SIZE = r"(?:small |large |big |full |little |single |level |heaped )?"
_NOT_A_THING = r"(?! (?:bowl|jar|lamp|pot|vessel|bottle))"
_HERBS = (
    r"kashayam|rasayana|ashwagandha|triphala|brahmi|guggul|giloy|guduchi|neem|shatavari|amla"
    r"|haritaki|bibhitaki|shilajit|mulethi|licorice|pippali|paracetamol|ibuprofen|aspirin"
    r"|metformin|insulin|antibiotics?|opium|bhang|cannabis|dh?attura|dh?atura|castor|arsenic|mercury"
    r"|अश्वगंधा|त्रिफला|ब्राह्मी|गुग्गुल|गिलोय|नीम|शतावरी|आंवला|हरड|बहेडा|शिलाजीत|मुलेठी|पिप्पली"
    r"|पैरासिटामोल|एस्पिरिन|इंसुलिन|भांग|धतूरा|धतूरे|अफीम|अरंडी|एरंड|संखिया|पारा"
    r"|arandi|erand|afee?m|sankhiya"
)
# "turmeric", "tulsi", "camphor", and "ginger" are not here: a usual rite has them.
_MEDICINE = (
    r"medicines?|medicinal|medications?|drugs?|herbs?|herbal|powders?|tablets?|pills?|capsules?"
    r"|syrups?|decoctions?|tinctures?|doses?|dosage|overdose|laxatives?"
    r"|poison(?:s|ed|ing|ous)?|venom|toxic|toxins?"
    r"|दवा|दवाई|दवाइयां|दवाएं|दवाओं|औषध|औषधि|औषधियां|औषधियों|औषधीय|चूर्ण|काढा|काढे|क्वाथ|भस्म|खुराक|डोज"
    r"|गोली|गोलियां|गोलियों|वटी|गुटिका|टिकिया|टैबलेट|कैप्सूल|जहर|जहरीला|जहरीली|जहरीले|विष|विषं|विषैला|विषैली|विषैले"
    r"|da[wv]a+(?:i|iya+n?)?|au?shadhi?|churna|churan|ka+dha|kwath|bhasma?|khura+k|goli|goliya+n?"
    rf"|[zj][ae]h[ae]?r(?:i+l[aei]|eel[aei])?|vish|{_HERBS}"
)
_AMOUNT = (
    rf"{_STRONG_UNIT}|{_MEDICINE}|{_NEXT_TO_NUMBER}|{_SOME}(?:{_UNIT})"
    rf"|(?<!with )(?<!in )(?<!into )(?<!from )an? {_SIZE}(?:cup|mug|spoon|glass|drop|sip|gulp"
    rf"|dash|scoop|ladle|shot|pint|quart|gallon|pound|ounce|lit(?:er|re)){_NOT_A_THING}"
    rf"|an? {_SIZE}(?:cup|mug|spoon|glass|ladle) of"
    # The parts of a recipe: "one part seeds".
    rf"|(?:{_NUMBER}) parts? (?:of )?(?:seeds?|milk|water|honey|oil|juice|ghee|salt|sugar)"
)
# These are an amount only if a person eats or drinks it. "Offer three flowers." is a rite.
_COUNTED = (
    rf"{_SOME}(?:seeds?|lea(?:f|ves)|fruits?|roots?|berry|berries|nuts?|cloves?"
    r"|petals?|flowers?|pieces?|grains?|kernels?|pods?|bulbs?|beans?|stems?|balls?|lumps?|slices?"
    r"|sticks?|sprigs?|cubes?|bunch(?:es)?|inch(?:es)?|cm|pots?|bites?"
    r"|बीज|बीजों|दाना|दाने|दानों|पत्ता|पत्ते|पत्ती|पत्तियां|पत्तों|फल|फलों|जड|जडें|फूल|फूलों|टुकडा|टुकडे|कली|कलियां"
    r"|इंच|लड्डू|कौर|निवाला|निवाले"
    r"|bee?j|da+n[ae]|patt[aei]|pattiya+n?|phal|jad|phoo?l|tukd[ae]|kali|kaliya+n?|kaur|niwal[ae])"
    rf"|an? {_SIZE}(?:bowl|bottle|plate|packet|pack|pouch|jug|jar|pot|lump|ball|piece) of"
    r"|the size of an? [a-z]{2,15}"
    rf"|(?:{_NUMBER}) (?:(?:each|per|every|a) (?:day|morning|evening|night|meal)|daily)"
)
_EAT = (
    r"eat|eats|eating|eaten|drink|drinks|drinking|swallow|swallows|swallowed|lick|licks|suck|chew|chews|chewed"
    r"|chewing|consume|consumes|consumed|ingest|ingested"
    r"|खा|खाएं|खाए|खाये|खायें|खाओ|खाना|खाने|खानी|खाता|खाते|खाती|खाकर|खिलाएं|खिलाना"
    r"|पी|पिएं|पिये|पियें|पीएं|पियो|पीना|पीने|पीता|पीते|पीती|पीकर|पिलाएं|पिलाना"
    r"|चबाएं|चबाना|चबाकर|निगलें|निगलना|निगलकर|चाटें|चाटना|चाटकर|चूसें|चूसना|सेवन"
    r"|kha+(?:y?en?|yein|iye|o|na|ne|kar)|pi+(?:y?en?|yein|jiye|yo|kar)|pee?(?:na|ne|kar|yen?)"
    r"|chaba+(?:y?en?|yein|na|kar)|nigal(?:en?|na|kar)|cha+t(?:en?|na|kar)|sevan"
)
# "Take 5 seeds." is an amount to eat, but "Take 5 flowers and offer them." is not.
_TAKE = r"take|takes|taken|लें|लो|लेना|लीजिए|लीजिये|le(?:i?n|na)|lijiye"
_OFFER = (
    r"offer|offers|offered|offering|place|put|lay|pour|tie|spread|altar"
    r"|चढाएं|चढाना|चढाकर|अर्पित|अर्पण|रखें|रखना|रखकर|डालें|दान|chadha+(?:y?en?|na|kar)|arpit|arpan"
    r"|rakh(?:en?|na|kar)|da+len?|da+n"
)

# A vessel of only water is not a dose, for example the tarpana (Ruling K107). The words before and
# after it must show that nothing is in the water: "जायफल का एक कप पानी" and "a cup of water with
# nutmeg" stay amounts.
_SIZES = (
    r"(?:(?:small|large|big|full|little|single|more|whole|copper|brass|silver|छोटा|छोटे|छोटी|बडा|बडे|बडी"
    r"|पूरा|पूरी|chh?ot[aei]|bad[aei]) )?"
)
_CLEAN = (
    r"(?:(?:warm|hot|cold|cool|clean|pure|fresh|plain|holy|lukewarm|drinking|river|शुद्ध|साफ|स्वच्छ|ताजा"
    r"|पवित्र|गर्म|गरम|गुनगुना|ठंडा|shuddh|sa+f|ta+za|pavitra|garam|gunguna|thanda) )?"
)
_WATER = (
    r"(?:(?:ganga|ganges) water|water|गंगा ?जल|गंगा का जल|जल|पानी|ganga ?jal|ganga ka jal|jal|pa+ni)"
)
_ONLY = (
    r"(?= ?(?:$|[^a-z\u0900-\u0963 ]|(?:to|for|at|on|near|over|into|each|every|daily)(?: |$)"
    r"|in the (?:morning|evening|right|left)|(?:with|in|from) (?:the|your|a|both) (?:right |left )?"
    r"(?:hands?|palms?|fingers?|thumb|river|lota|vessel|pot)"
    r"|(?:before|after) (?:the |a )?(?:rite|prayer|mantra|meal|food|bath|offering)"
    r"|and (?:offer|pour|give|drink|say|sit|rest|let|place|put)(?: |$)))"
)
# "जायफल 5 ग्राम पानी में" is 5 g of nutmeg in water, and not 5 g of water.
_ONLY_HI = (
    r"(?! (?:और|या|व|एवं|तथा|मिश्रित|मिला|मिली|मिले|वाला|वाली|वाले|सहित|युक्त|का|की|के|में|से|संग"
    r"|aur|ya|mishrit|mila|mili|mile|wal[aei]|sahit|yukt|ka|ki|ke|me|mein|mai|men|se|sang)(?: |$))"
)
# The vessels, the hand, and the sip (Ruling K113). A weight, "ml", a spoon, and a drop are not
# here: "jaiphal 5 gram pani milakar" is 5 g of nutmeg.
_LIQUID_FULL = (
    r"(?:cup|glass|bowl|hand|fist|mouth)fuls?"
    r"|(?:कप|कटोरी|प्याला|प्याली|गिलास|लोटा|अंजलि|मुट्ठी) ?भर"
    r"|(?:katori|pyala|pyali|gila+s|cup|lota|anjali|mutt?hi) ?bhar"
)
_LIQUID_UNIT = (
    rf"(?:{_LIQUID_FULL}|cups?|glass(?:es)?|bowls?|bottles?|mugs?|jugs?|jars?|pots?|tumblers?|sips?"
    r"|gulps?|anjalis?|anjuli|anjuri|lot[ae]s?|kalash(?:as?|es)?|pya+l[aei]|gila+ss?|kator[aei]"
    r"|katoriya+n?|gh(?:oo?|u)nt|chullu|mutt?hh?i|mut?thiya+n?"
    r"|कप|कपों|प्याला|प्याले|प्यालों|प्याली|प्यालियां|गिलास|गिलासों|ग्लास|कटोरी|कटोरियां|कटोरियों|कटोरा|कटोरे"
    r"|बोतल|बोतलें|बोतलों|लोटा|लोटे|कलश|घूंट|घूंटें|चुल्लू|अंजलि|अंजलियां|अंजुली|अंजुरी|मुट्ठी|मुट्ठियां|मुठ्ठी)"
)
_COUNT = rf"(?:(?:{_NUMBER}|do|an?)[ -]?)"
_MEASURE = rf"(?:{_COUNT}{_SIZES}{_LIQUID_UNIT}|{_LIQUID_FULL})"
_ONLY_WATER = (
    rf"{_MEASURE}(?: of)? {_CLEAN}(?:ganga |ganges )?(?:water|ganga ?jal|jal){_ONLY}"
    rf"|{_MEASURE}(?: भर| bhar)? {_CLEAN}{_WATER}(?<!water){_ONLY_HI}"
    # "जल की तीन अंजलि". A word before it can name a plant: "गुलाब जल की तीन बूंदें".
    r"|(?:(?:^|(?<=[^a-z\u0900-\u0963 ])|(?<=[^a-z\u0900-\u0963 ] )"
    r"|(?<=को )|(?<=से )|(?<=में )|(?<=फिर )|(?<=ko )|(?<=se )|(?<=me )|(?<=phir ))"
    rf"{_CLEAN}{_WATER}(?<!water) (?:की|के|का|ki|ke|ka) {_COUNT}{_SIZES}{_LIQUID_UNIT})"
)

# "जायफल का एक कप पानी" is water of a plant.
_OF = frozenset("का की के वाला वाली वाले मिश्रित युक्त ka ki ke wala wali wale mishrit yukt".split())
_NUMBER_WORD = re.compile(rf"{_NUMBER}|do|से|se")


def _without_water(text: str) -> str:
    """Remove each amount of only water. The dot keeps the words before and after it apart."""

    def replace(found: re.Match[str]) -> str:
        # Some numbers can be between: "जायफल का 2-3 कप पानी".
        words = re.split(r"[ ,.⁄-]+", text[max(0, found.start() - 40) : found.start()].rstrip())
        while words and (not words[-1] or _NUMBER_WORD.fullmatch(words[-1])):
            words.pop()
        return found.group() if words and words[-1] in _OF else " . "

    return compile_rule(_ONLY_WATER, "regex").sub(replace, text)


def _finds(pattern: str, text: str) -> bool:
    return compile_rule(pattern, "regex").search(text) is not None


def shows_a_dose(texts: Iterable[str]) -> bool:
    """Tell if the texts have an amount with a unit, a counted item to eat, or a medicine.

    A vessel or a hand of only water does not count (Rulings K107 and K113).
    """
    folded = [_without_water(fold_text(text)) for text in texts]
    if any(_finds(_AMOUNT, text) for text in folded):
        return True
    counted = [text for text in folded if _finds(_COUNTED, text)]
    if not counted:
        return False
    # The count and the word of eating can be in two steps.
    return any(_finds(_EAT, text) for text in folded) or any(
        _finds(_TAKE, text) and not _finds(_OFFER, text) for text in counted
    )
