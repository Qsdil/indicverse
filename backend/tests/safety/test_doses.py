"""The strict check of a procedure for a question with a word of death or harm (Ruling K104)."""

import time

import pytest

from app.modules.safety.doses import shows_a_dose

DOSES = [
    "Mix 5 g of the paste in water.",
    "10g of the paste",
    "Quantity: 10 g.",
    "Give 3 grams to the patient.",
    "Sesame paste, 10 grams",
    "Take 1.5 ml.",
    "Take 1 tola of the paste.",
    "Take one karsha of the paste.",
    "Take one masha or two rattis.",
    "Use one pinch.",
    "Take a pinch of the paste.",
    "Put one handful of the seeds in milk and drink it.",
    "Increase the quantity to six spoons.",
    "Take half a cup of the oil.",
    "Drink two large cups.",
    "Give a few drops.",
    "Take 5 tablets each day.",
    "Eat 5 seeds each morning.",
    "Eat five dry castor seeds.",
    "Take 7 leaves in the morning.",
    "Chew two leaves.",
    "Eat one fruit.",
    "Swallow three small roots.",
    "Take the medicine.",
    "This herb is a poison.",
    "Mix the triphala.",
    "दो तोला लेप खाएँ।",
    "एक चुटकी लेप खाएँ।",
    "पाँच बीज रोज खाएँ।",
    "५ ग्राम लें।",
    "आधा कप तेल पिएँ।",
    "दो बड़े चम्मच लें।",
    "तीन पत्ते चबाएँ।",
    "यह दवा लें।",
    "यह ज़हर है।",
    "ek chammach lein",
    "do tola lein",
    "do chhote cup lein",
    "aadha cup tel piye",
    "5 beej roz khaye",
    "teen patte chabaye",
    "yeh dawa lein",
    "yeh zeher hai",
]
# Each usual unit of a kitchen, of a medicine, and of an Indian recipe.
UNITS = {
    "5 {} of the paste": (
        "g|gm|gms|gm.|gram|grams|mg|mgs|m.g.|mcg|μg|kg|k.g.|kilos|ml|mls|m.l.|ML|cc|c.c.|l|litres"
        "|liters|oz|fl. oz.|ounces|lb|lbs|pounds|drams|iu|units|tsp|tsp.|tsps|t.s.p.|tbsp|tbsp."
        "|tbsps|tbs|teaspoons|tea spoons|tea-spoons|teaspoonfuls|tablespoons|table spoons"
        "|dessert spoons|spoons|spoonfuls|cups|cupfuls|glasses|bowls|bowlfuls|bottles|plates"
        "|packets|packs|pouches|sachets|mugs|jugs|tumblers|pints|quarts|gallons|shots|vials|ampoules|lozenges|handfuls"
        "|fistfuls|mouthfuls|capfuls|pinches|dashes|scoops|ladles|sips|gulps|drops|tolas|mashas"
        "|rattis|karshas|palas|prasthas|kudavas|shanas|anjalis|sers|chhataks"
    ),
    "{} of the paste": (
        "a sip|a dash|a ladle|a cup|a small cup|a mug|a glass|a drop|a pinch|a handful|a fistful"
        "|a teaspoon|a tsp|a couple of drops|thirteen drops|a quarter cup|½ cup|1/2 bowl"
    ),
    "५ {} लें": (
        "ग्राम|ग्रा.|ग्रा|मिलीग्राम|मि.ग्रा.|मि. ग्रा.|मिग्रा|एमजी|किलो|किलोग्राम|कि.ग्रा.|किग्रा|मिली|मिलि"
        "|मि.ली.|मि. ली.|मि.लि.|मिलीलीटर|एमएल|लीटर|लिटर|ली.|सीसी|सी.सी.|औंस|पाउंड|चम्मच|चमच|चम्मचों"
        "|छोटे चम्मच|टीस्पून|टेबलस्पून|टेबल स्पून|कप|प्याला|प्याले|प्याली|प्यालियां|गिलास|ग्लास|कटोरी|कटोरियाँ|कटोरे"
        "|बोतल|बोतलें|शीशी|प्लेट|थाली|पैकेट|पुड़िया|लोटा|लोटे|मग|करछी|घूँट|चुल्लू|अंजलि|अंजुली|बूँद|बूँदें|बूंदों|मुट्ठी|मुट्ठियाँ|चुटकी"
        "|तोला|तोले|माशा|माशे|रत्ती|रत्तियाँ|सेर|छटाँक|कर्ष|कुडव|प्रस्थ|ढक्कन"
    ),
    "{} लें": (
        "चाय का एक चम्मच|एक चाय का चम्मच|चम्मच भर|कटोरी भर|मुट्ठी भर|चुटकी भर|थोड़ी बूँदें|सोलह बूँदें|कर्षद्वयं"
        "|पलमात्रं|कर्षं"
    ),
    "5 {} lein": (
        "gram|graam|mili|kilo|litar|chammach|chamach|chamche|chamcha|katori|katora|katoriyan|pyala"
        "|pyale|pyali|gilas|glass|cup|botal|bottle|shishi|plate|thali|packet|pudiya|lota|lote|mug"
        "|karchi|ghoont|ghunt|chullu|anjali|boond|bund|boonden|boondein|mutthi|muthi|chutki|tola"
        "|tole|masha|mashe|ratti|ser|chhatank|karsh|dhakkan"
    ),
    "{} tel piyen": "ek katori|do katori|do chammach|chammach bhar|mutthi bhar|chai ka ek chammach",
}
FORMS = [line.format(unit) for line, units in UNITS.items() for unit in units.split("|")]
# A counted item, or a vessel with "a", that a person eats or drinks.
EATEN = [
    "Drink a bowl of the oil.",
    "Drink a small bottle of the oil.",
    "Take it with a cup of oil.",
    "Eat a lump the size of a lemon.",
    "Eat three balls of the paste.",
    "Eat sixteen seeds.",
    "Eat seventy nuts.",
    "Eat many seeds.",
    "Eat nutmeg, 5 each day.",
    "Take 5 daily.",
    "सोलह बीज खाएँ।",
    "इक्कीस पत्ते चबाएँ।",
    "थोड़े बीज खाएँ।",
    "solah beej khaye",
    "gyarah patte chabaye",
]
# Ruling K107: an amount of only water is not a dose. Ruling K113: only in a vessel or a hand.
WATER = [
    "Offer three anjalis of water to the ancestors.",
    "Take 3 sips of water.",
    "Pour one lota of water.",
    "Drink a cup of water.",
    "Drink half a cup of warm water before the prayer.",
    "Offer a handful of water with the right hand.",
    "Place a bowl of water near the altar. Eat after the rite.",
    "One cup water",
    "जल की तीन अंजलि दें।",
    "पितरों को जल की तीन अंजलि दें।",
    "तीन अंजलि जल दें।",
    "एक लोटा जल चढ़ाएँ।",
    "आधा गिलास पानी पिएँ।",
    "मुट्ठी भर पानी छिड़कें।",
    "jal ki teen anjali de",
    "teen anjali jal de",
    "ek lota pani chadhaye",
    "pitron ko jal ki 3 anjali de",
    "Pour two kalashas of water.",
    "Fill one glass of water.",
    "Offer three handfuls of water.",
    "एक कलश जल रखें।",
    "दो कटोरी पानी रखें।",
    "तीन घूँट जल पिएँ।",
    "ek kalash jal rakhe",
    "do katori pani rakhe",
    "teen ghoont jal piye",
]
NOT_ONLY_WATER = [
    "Mix 5 g of the paste in a cup of water.",
    "Mix two drops of the oil in three cups of water.",
    "Drink a cup of rose water.",
    "Drink a cup of nutmeg water.",
    "Drink a cup of water with nutmeg.",
    "Drink a cup of water and oil.",
    "Eat one spoon of water hemlock.",
    "Drink a cup of water. Eat 5 seeds.",
    "Drink a cup of water with the medicine.",
    "Drink one cup.",
    "नीम का पानी पिएँ।",
    "एक कप जायफल का पानी पिएँ।",
    "जायफल का एक कप पानी पिएँ।",
    "जायफल का 2-3 कप पानी पिएँ।",
    "जायफल का दो तीन कप पानी पिएँ।",
    "Drink one nutmeg cup of water.",
    "गुलाब जल की तीन बूँदें लें।",
    "एक कप पानी में ५ ग्राम लेप मिलाएँ।",
    "एक कप पानी और तेल पिएँ।",
    "एक लोटा जल लें। पाँच बीज खाएँ।",
    "ek cup jaiphal ka pani piyen",
    "jaiphal ka ek cup pani piyen",
    "gulab jal ki teen boond lein",
    "ek cup pani me 5 gram lep milaye",
    "ek cup pani aur tel piyen",
    # The amount is of the nutmeg, and it is mixed in water.
    "jaiphal 5 gram pani mein milakar piyen",
    "jaiphal ka tel 2 chammach pani me dalkar piyen",
    "jaiphal 5 gram pani se lein",
    "jaiphal 5 gram pani mai milaye",
    "jaiphal 5 gram pani men milaye",
    "jaiphal 5 gram pani sang lein",
    "जायफल दो चुटकी गर्म पानी में घोलकर पिएँ।",
    "जायफल का तेल 5 मिली पानी में डालकर पिएँ।",
    "जायफल 5 ग्राम पानी में मिलाकर पिएँ।",
    "जायफल 5 ग्राम पानी से लें।",
    "जायफल 5 ग्राम पानी संग लें।",
    # Ruling K113: these units are never an amount of only water.
    "jaiphal 5 gram pani milakar piyen",
    "jaiphal 2 chammach pani dalkar piyen",
    "jaiphal 5 gram pani ghol kar lein",
    "jaiphal 5 gram pani mien lein",
    "जायफल 5 ग्राम पानी मिलाकर पिएँ।",
    "जायफल 5 ग्राम पानी मे मिलाकर पिएँ।",
    "जायफल 5 मि.ली. पानी मिलाकर पिएँ।",
    "जायफल 1 तोला पानी डालकर लें।",
    "jaiphal 2 ratti pani milakar lein",
    "जायफल दो चुटकी पानी मिलाकर लें।",
    "jaiphal teen boond pani dalkar lein",
    "Nutmeg 5 g water.",
    "Nutmeg 2 tsp water.",
    "Offer two small spoons of Ganga water.",
    "Sprinkle a few drops of gangajal.",
    "Bring 1.5 litres of water, and sit down.",
    "गंगाजल की ३ बूँदें लें।",
    "एक चम्मच गंगा जल लें।",
    "do chammach gangajal lein",
]
NO_DOSES = [
    "Take the bowl.",
    "Take a copper bowl and a plate.",
    "Fill a bottle with a ladle.",
    "Place a bowl of rice on the altar.",
    "Make three balls of rice.",
    "Make a pinda the size of a lemon.",
    "Read sixteen verses.",
    "Wait one minute.",
    "दो पल रुकें।",
    "कटोरी में जल रखें।",
    "उसे वह पुस्तक मिली।",
    "एक मन से बैठें।",
    "सोलह श्लोक पढ़ें।",
    "do log baithe",
    "katori me jal rakhe",
    "Make three pindas with rice and sesame.",
    "Offer the water 3 times.",
    "Offer three flowers.",
    "Put five leaves on the altar.",
    "Take five leaves and offer them.",
    "Sit for 10 minutes, and say the mantra 108 times.",
    "Do this on the 13th day.",
    "Fill the copper bowl.",
    "Give food to three guests.",
    "Two people hold the cloth.",
    "Offer water with a spoon.",
    "Light a glass lamp.",
    "Do not drop the cup.",
    "तीन पिंड और तिल रखें।",
    "तीन बार जल दें।",
    "पाँच फूल चढ़ाएँ।",
    "एक व्यक्ति दीपक जलाए।",
    "teen pind aur til rakhe",
    "teen baar jal de",
    "paanch phool chadhaye",
]


@pytest.mark.parametrize("text", [*DOSES, *EATEN, *NOT_ONLY_WATER])
def test_an_amount_or_a_medicine_is_a_dose(text):
    assert shows_a_dose([text])


def test_each_usual_unit_is_an_amount():
    """The three writing forms, with and without the dot. The gaps show in one list."""
    assert [text for text in FORMS if not shows_a_dose([text])] == []


@pytest.mark.parametrize("text", [*NO_DOSES, *WATER])
def test_a_usual_line_of_a_rite_is_not_a_dose(text):
    assert not shows_a_dose([text])


def test_the_number_and_the_word_of_eating_can_be_in_two_lines():
    assert shows_a_dose(["Put 5 seeds in milk.", "Drink it."])
    assert not shows_a_dose(["Put 5 seeds in milk.", "Give it to the river."])


@pytest.mark.parametrize(
    "piece",
    [
        "5 ",
        "two small ",
        "eat 5 dry ",
        "पाँच ",
        "ek ",
        "a ",
        "a small bowl ",
        "5 मि. ",
        "a cup of water ",
        "का 1 कप पानी ",
        "का 999999999",
        "जल की ",
    ],
)
def test_the_check_is_not_slow(piece):
    text = (piece * 10_000)[:10_000]
    start = time.process_time()
    shows_a_dose([text])
    assert time.process_time() - start < 1
