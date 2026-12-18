"""Word lists for leaving tea/coffee interruptions out of the transcript.

Used by pipeline/refreshments.py (switch: settings.MARK_REFRESHMENT_CHATTER).
Edit freely: one word or phrase per line, in quotes, followed by a comma.

  * Capital letters don't matter ("Tea" = "tea").
  * Plurals are automatic: "samosa" also matches "samosas", "sandwich" also
    matches "sandwiches". No need to add both.
  * A phrase can have spaces ("green tea"). It also matches without the space
    ("greentea") or with extra spaces.
  * Only whole words match: "tea" does not match "team".

Changes apply to meetings processed after the change (restart the server).
"""

# ---------------------------------------------------------------------------
# 1. DRINKS AND SNACKS
# A sentence from an OutSider that mentions one of these AND either offers it
# (list 2) or is short is left out of the transcript.
# ---------------------------------------------------------------------------
DRINKS_AND_SNACKS = [
    # tea
    "tea",
    "green tea",
    "chai",
    "chae",
    "chaye",
    "chay",
    "cha",
    "kehwa",
    "kahwa",
    "qehwa",
    "doodh pati",
    # coffee
    "coffee",
    "cappuccino",
    "latte",
    "espresso",
    # other drinks
    "water",
    "paani",
    "pani",
    "juice",
    "cold drink",
    "soft drink",
    "soda",
    "coke",
    "pepsi",
    "sprite",
    "lassi",
    # what goes with them
    "milk",
    "sugar",
    "cream",
    "cup",
    "mug",
    "kettle",
    # snacks
    "biscuit",
    "cookie",
    "snack",
    "samosa",
    "sandwich",
    "refreshment",
    # general
    "something to drink",
    "something to eat",
    "anything to drink",
    "anything to eat",
    "kuch piyen",
    "kuch pienge",
    "kuch lenge",
    "kuch khayen",
]

# ---------------------------------------------------------------------------
# 2. WAYS OF OFFERING OR SERVING
# "Would you like …", "Shall I bring …", "Sir, chai lenge?"
# ---------------------------------------------------------------------------
OFFER_PHRASES = [
    # asking
    "would you",
    "would anyone",
    "would anybody",
    "do you want",
    "do you need",
    "do you like",
    "does anyone",
    "does anybody",
    "anyone want",
    "anyone for",
    "anybody want",
    "anybody for",
    "wanted to ask",
    # offering to get it
    "can i get",
    "can i bring",
    "can i offer",
    "can i make",
    "can i serve",
    "could i get",
    "could i bring",
    "could i offer",
    "could i make",
    "could i serve",
    "shall i get",
    "shall i bring",
    "shall i offer",
    "shall i make",
    "shall i serve",
    "should i get",
    "should i bring",
    "should i offer",
    "should i make",
    "should i serve",
    "may i get",
    "may i bring",
    "may i offer",
    "may i make",
    "may i serve",
    "i'll get",
    "i will get",
    "i'll bring",
    "i will bring",
    "i'll make",
    "i will make",
    # serving it
    "is ready",
    "are ready",
    "here is",
    "here's",
    "here are",
    "your tea",
    "your coffee",
    "your chai",
    "for you",
    "which one of you",
    "who wanted",
    "who asked for",
    "i brought",
    "brought you",
    "brought some",
    "i got you",
    "managed to get",
    "is there",
    "anyone making",
    # Roman Urdu
    "lenge",
    "lein ge",
    "loge",
    "piyenge",
    "pienge",
    "piyen",
    "laun",
    "laaun",
    "le aaun",
    "le aun",
    "lao",
    "chahiye",
]

# ---------------------------------------------------------------------------
# 3. POLITENESS ONLY
# If an OutSider's line is left with nothing but these words after the offer
# is removed ("Excuse me, sir."), the whole line goes. Single words only.
# ---------------------------------------------------------------------------
POLITENESS_WORDS = [
    "excuse", "me", "sir", "madam", "maam", "ma'am", "sorry", "to", "interrupt",
    "hello", "hi", "salam", "salaam", "assalam", "assalamu", "o", "alaikum", "alaykum",
    "aoa", "ji", "jee", "please", "um", "uh", "so", "and", "also", "everyone", "all",
]

# ---------------------------------------------------------------------------
# 4. SHORT ANSWERS
# Right after an offer, a short sentence (up to 10 words) made only of these
# words is an answer to it ("Yes please", "No thanks, sir") and goes too.
# A short sentence that names a drink or snack ("Two teas") always counts.
# Single words only.
# ---------------------------------------------------------------------------
ANSWER_WORDS = [
    "yes", "yeah", "yep", "sure", "ok", "okay", "no", "nope", "not", "now", "thanks",
    "thank", "you", "please", "later", "maybe", "one", "two", "three", "for", "me",
    "us", "too", "same", "both", "fine", "good", "great", "just", "with", "without",
    "sugar", "black", "han", "haan", "haa", "ji", "jee", "nahi", "nahin", "shukriya",
    "bas", "theek", "hai", "le", "aao", "aaen", "sir", "a", "an", "the", "cup", "of",
    "cups", "i'm", "im", "i", "am", "we're", "we", "are", "would", "like", "love",
]
