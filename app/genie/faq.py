"""Questions with one fixed answer: what Twiggy does not do, such as another address, a later time, coupons or health
advice, what Genie is, and where a feature is on the page.

Code answers these and takes them out of the message before the model or the planner reads it. A model is happy
to write "Scheduled for 8 pm!" about an order that goes to the kitchen at once.
"""

import re
from typing import NamedTuple

from app.genie.words import SMALL_TALK
from app.places import CITY_CENTRES
from app.services.catalog import FILLER, split_words

# Up to where a place or a note runs: "to my office in Whitefield, please" -> "my office in Whitefield".
_REST = r"[^,.!?;]*?(?=\s+(?:and|but|please|instead|aur)\b|[,.!?;]|$)"
_ADDRESS = r"[^.!?;]*?(?=\s+(?:and|but)\b|[.!?;]|$)"  # has commas in it: "12, MG Road"
_CLOCK = r"\d{1,2}(?:[:.]\d{2})? ?(?:am|pm|o'?clock|baje)\b"
_PAY = r"cod|cash on delivery|upi|g ?pay|google ?pay|phone ?pe|paytm|(?:credit|debit) cards?|net ?banking"
_FRIENDS = r"friends?|roommates?|flatmates?|colleagues?|family|others|wife|husband|brother|sister|people"
_RIDER = r"chef|cook|kitchen|restaurant|rider|driver|delivery (?:guy|boy|person|partner|man)"
_END = r"(?=\s*(?:$|[,.!?;]|and\b|please\b|but\b|on\b|in\b|with\b|for\b|aur\b))"


class Topic(NamedTuple):
    asked: re.Pattern
    english: str
    hinglish: str

    def say(self, address: str, hinglish: bool) -> str:
        return (self.hinglish if hinglish else self.english).format(address=address)


def _any(*patterns: str) -> re.Pattern:
    return re.compile("|".join(patterns), re.IGNORECASE)


ADDRESS = Topic(
    _any(
        r"\b(?:deliver|send|ship|bring)(?:ing|ed)?(?: (?:it|this|that|them|these|food|the (?:food|order)))? (?:to|at) "
        rf"(?!me\b|us\b|\d+\W*$|{_CLOCK}|once\b|night\b|the earliest|my (?:home|house|place|door\w*|address)\b){_REST}",
        rf"\bto (?:my|our) (?:office|work|hostel|hotel|college|friend|parents?|mom|dad)\b{_REST}",
        rf"\b(?:change|update|edit|switch)(?: my| the)?(?: delivery)? (?:address|location|city)\b{_ADDRESS}|\bwrong address\b",
        rf"\bmy (?:new |current |delivery )?address is\b{_ADDRESS}",
        r"\b(?:(?:can|do|will|could) you )?deliver (?:it )?(?:here|there)\b|\bi(?:'m| am) (?:at|in) (?:work|(?:the |my |a )?(?:office|hotel|hostel))\b",
        r"\bi(?:'m| am)(?: \w+)? in (?:bengaluru|bangalore|mumbai|bombay|delhi|hyderabad|chennai|pune|gurgaon|gurugram|noida|kolkata|goa)\b"
        r"(?: (?:today|now|right now|this week|these days|for work))?",
        r"\b(?:mere |meri )?(?:office|hostel) (?:pe|par|mein|me) (?:bhej|deliver|mangwa)\w*(?: (?:do|dena|dijiye))?",
        r"\b(?:address|pata) (?:change|badal)\w*(?: (?:karo|kar ?do))?",
    ),
    "Orders go to the address in your profile: {address}. To change it, open your profile at the top.",
    "Order aapki profile wale address par jata hai: {address}. Badalne ke liye upar apni profile kholiye.",
)
LATER = Topic(
    _any(
        r"\b(?:schedule|pre-?order)\b(?: (?:it|this|that|an? order|(?:the|my) order|delivery)\b)?",
        rf"\b(?:at|for|around|after) {_CLOCK}(?: (?:today|tonight|tomorrow))?",
        rf"(?<!by )(?<!before )\b{_CLOCK}(?! (?:tak|se pehle))(?: (?:ko|ke baad|par|pe))?",
        r"\bfor (?:tomorrow|later)\b(?:'?s)?(?: (?:morning|afternoon|evening|night|breakfast|lunch|dinner))?",
        r"\btomorrow(?:'?s)? (?:morning|afternoon|evening|night|breakfast|lunch|dinner)\b",
        r"\b(?:order|deliver|send|bring)(?: (?:it|this|them))? (?:later|tomorrow)\b|^\W*(?:tomorrow|kal)\W*$",
        r"\b(?:at|for|around|after) \d{1,2}[:.]\d{2}\b|\b(?:i|we)'?ll be (?:home|there|back|free) (?:in|by|at|after)\b[^,.;!?]*",
        r"\bkal (?:subah|dopahar|shaam|raat|ke liye)\b",
    ),
    "I can't hold an order for later: the kitchen starts as soon as you say yes.",
    "Order baad ke liye nahi rakh sakta: aapke haan kehte hi kitchen shuru ho jata hai.",
)
COUPON = Topic(
    _any(
        r"\b(?:(?:apply|use|add|enter|have|with|any|got|get|is there|are there|do you have|a|an|the|my|some|give me) )*"
        r"(?:coupons?|promos?|vouchers?|discounts?|cash ?back|offers|deals)\b(?: codes?)?(?: [a-z]+\d+\w*)?"
        rf"(?: (?:on|for|to|if|with) {_REST})?",
        r"\b\d+ ?% off\b|\b(?:is there |do you have |any |an? )*(?:loyalty|reward|membership|subscription|referral)s?\b(?: (?:program\w*|points?|plans?|bonus))?|"
        r"\b(?:do|can|will) i (?:get|earn|collect) (?:any )?points\b",
    ),
    "There are no coupons, discounts or memberships here.",
    "Yahan koi coupon, discount ya membership nahi hai.",
)
FEES = Topic(
    _any(
        r"\b(?:(?:what(?:'s| is| are)|is there|are there|any|a|the|no|without) )*(?:delivery|packing|packaging|platform|service|extra|hidden|other) "
        r"(?:fees?|charges?|costs?)\b|\bhow much (?:is|for)(?: the)? delivery\b|\bis (?:the )?delivery free\b|\bfree delivery\b|\b(?:gst|taxe?s?)\b(?! (?:bill|invoice))",
        r"\b(?:(?:what(?:'s| is)|is there|do you have) )?(?:the |a |any )?min(?:imum)?\.? (?:order|bill)(?: (?:value|amount|size))?\b",
        r"\bdo you (?:guys )?(?:charge|take|add) (?:me |us )?(?:any(?:thing)? )?(?:more|extra|commission)\b[^.!?]*|"
        r"\bare (?:your|the) prices (?:higher|more|the same|same)\b[^.!?]*",
    ),
    "There are no delivery fees, no taxes and no minimum: the total is what the dishes cost.",
    "Delivery fee, tax ya minimum order nahi hai: total sirf dishes ka daam hai.",
)
PAYMENT = Topic(
    _any(
        rf"\b(?:(?:i'll|i will|i want to|can i|let me) )?pay(?:ing)? (?:(?:by|with|via|using|through|on|in) )?(?:my )?(?:{_PAY}|cash|card|delivery)\b",
        rf"\b(?:invoice|receipt)\b|\b(?:{_PAY})\b|\b(?:can i |i'll )?pay (?:later|after (?:delivery|that|i get it))\b",
        r"\b(?:how|when) (?:do|can|should|will) (?:i|we) pay\b|\bpayment (?:options?|methods?|modes?|link)\b|\brefunds?\b|\bmoney back\b[^.!?]*",
        rf"(?<!much )(?<!what )\bdo (?:i|we) (?:have|need) to pay\b[^.!?]*|\bis (?:the )?payment\b[^.!?]*|\b(?:accept|take) (?:{_PAY}|cash|cards?|sodexo|wallets?|(?:meal|food) cards?)\b",
        r"\b(?:can|may|will) i (?:get|have) (?:an? |the )?(?:gst )?(?:bill|invoice|receipt)\b",
        r"\b(?:paise|paisa|payment) (?:kab|kaise|kahan)(?: \w+){0,2}",
    ),
    "Nothing is charged here, so there is nothing to pay or refund.",
    "Yahan paise nahi lagte, toh payment ya refund ki zaroorat nahi.",
)
NUTRITION = Topic(
    _any(
        r"\b(?:how (?:many|much) |(?:(?:under|below|less than|max|within|up to) )?\d+ )?"
        r"(?:calories|kcal|protein|carbs|nutrition(?:al)?(?: (?:info|information|values?|facts))?)\b"
        rf"(?:(?: (?:are|is))?(?: there)? in {_REST})?",
        r"\bsugar[- ]?free\b|\b(?:no|less|low|without)(?: in)? sugar\b|\b(?:which (?:one |of (?:these|them) )?(?:is|are)|the) (?:the )?"
        r"(?:healthiest|healthier|lightest|lighter)\b(?: (?:one|dish|option))?",
    ),
    "Restaurants don't tell me about sugar, calories or protein, so I can't say.",
    "Restaurant sugar, calories ya protein nahi batate, isliye main bhi nahi bata sakta.",
)
PORTION = Topic(
    _any(
        r"\bis (?:it|this|that|one|one plate) (?:really |very )?(?:filling|a lot of food)\b|\bhow (?:big|large) (?:is|are) (?:it|they|(?:the |a |one )?[a-z]+)\b|\bportion sizes?\b|\bhow many pieces\b[^.!?]*|"
        r"\bhow many [a-z]+ (?:come|comes|are|do (?:i|we|you) (?:get|give)) (?:there )?(?:with|in|on) (?:it|that|this|(?:one|a|the) plate)\b[^.!?]*",
        r"\b(?:is|are|isn't|won't) (?:it|this|that|they|these|those)(?: be)? (?:a bit |a little )?too (?:much|little)(?: food)?\b[^.!?]*|"
        r"\b(?:an? )?half (?:a )?(?:plate|portion)s?\b(?: of\b| possible\b)?|\bhow many people\b[^.!?]*\b(?:serve|feed|for)\b|\bis (?:it|this|that|one|one plate) (?:big |large )?enough(?: for)?\b[^.!?]*",
        r"\b(?:is there |do you have )?(?:an? |the )?(?:bigger|larger|smaller) (?:one|portion|size|plate|serving)s?\b[^.!?]*",
        r"\bkitn[ei] log(?:on)? ke liye\b[^.!?]*|\bwhich\b[^.!?]*\bfilling\b[^.!?]*",
        r"\btoo much (?:food )?for (?:me|one)\b(?:\W+smaller\b)?|^\W*smaller\W*$|"
        r"\bmake it (?:bigger|larger|smaller)\b|^\W*(?:just |only )?(?:a )?half\W*$",
    ),
    "Restaurants don't tell me how big a portion is, so I count one plate for each person.",
    "Restaurant nahi batate ki plate kitni badi hai, isliye main har insaan ke liye ek plate ginta hoon.",
)
HEALTH = Topic(
    _any(
        r"\b(?:(?:i am|i'm|im|i have|i've got|my \w+ (?:is|has)|for (?:a|my)|good for|safe for|okay for|with) )*(?:a |an )?"
        r"(?:diabet(?:ic|es)|sugar patient|(?:high |low )?(?:bp|blood pressure|cholesterol)|hypertension|"
        r"(?:heart|kidney|liver) (?:patient|problem|disease|condition)|pregnan(?:t|cy)|fever|acidity|loose motions?|food poisoning|"
        r"(?:sore|bad) throat|(?:upset|bad) (?:stomach|tummy)|(?:stomach|head)[ -]?ache)\b(?: (?:person|patient|friendly|diet))?",
        r"\b(?:i have|i've got|i've|with|for|got) a (?:bad |terrible )?cold\b(?=\W*$|\W+(?:and|so|today|get)\b)",
    ),
    "I can't tell what suits a health condition: restaurants don't tell me about sugar or salt. Please go by your doctor's advice.",
    "Kaunsa khana aapki health ke liye theek hai, yeh main nahi bata sakta: restaurant sugar ya namak nahi batate. Doctor ki salah maaniye.",
)
NOTES = Topic(
    _any(
        rf"\b(?:with |add |put )?extra (?:[a-z]+ )?(?:cheese|chutney|sambar|gravy|raita|sauce|ketchup|salt|coriander|cutlery|ghee|butter|pav){_END}",
        rf"\b(?:chutney|sambar|gravy|raita|sauce|butter|papad|onions?) (?:extra|zyada|alag se|on the side){_END}",
        r"\bmake (?:it|them) (?:a (?:bit|little) )?(?:less |not (?:too )?|extra |more )?(?:oily|salty|crispy|crunchy|hot)\b|\bless (?:oil|salt)y?\b",
        r"\b(?:no|without|(?:don't|do not) (?:need|want|send|include)(?: any| the)?) (?:oil|salt|coriander|cutlery|ice|spoons?|napkins?|tissues?)\b|\bone (?:[a-z]+ ){1,3}extra (?:spicy|crispy)\b",
        r"\b(?:extra |zyada |kam |thoda )?(?:spicy|teekha|tikha|masala|crispy|namak) (?:kar|bana|daal|dal)(?: ?ke| ?kar| ?na| ?do)?(?: (?:bhej\w*|dena|do))?\b",
        rf"\b(?:tell|ask) (?:the |your )?(?:{_RIDER})\b{_REST}",
        rf"\bleave (?:it|the (?:food|order|bag|parcel)) (?:at|with|outside|near|by)\b{_REST}",
        rf"\b(?:don't|do not) ring\b{_REST}|\bcall me (?:when|before|on)\b{_REST}|\b(?:add|leave|write|send|give)(?: you| them)? (?:an? |some )?(?:note|instruction|request)s?\b{_REST}",
    ),
    "I can't pass notes to the kitchen or the rider.",
    "Kitchen ya rider ko note nahi bhej sakta.",
)
PICKUP = Topic(
    _any(
        rf"\b(?:book|reserve)(?: me| us)? (?:a |the )?table\b{_REST}",
        r"\bdine[- ]?in\b|\btake ?away\b|\bself[- ]?pick ?up\b|\bpick (?:it|them) up(?: myself)?\b",
    ),
    "Twiggy only delivers: no tables and no pickup.",
    "Twiggy sirf delivery karta hai, table ya pickup nahi.",
)
PROFILE = Topic(
    _any(
        r"\b(?:change|update|increase|raise|lower|reduce|set|edit|remove|delete)(?: [a-z]+){0,3}? (?:my|the) (?:usual |default )?"
        rf"(?:budget|diet|allerg\w+|profile|name|email|password)\b(?! (?:to )?\d){_REST}",
        r"\bi(?:'m| am) (?:not|no longer) (?:allergic|jain|veg|vegetarian|vegan|eggetarian)\b(?: to [a-z]+)?(?: (?:any ?more|any longer|today|now))?",
        r"\bi (?:have |just )?changed my (?:diet|allerg\w+)\b[^.!?,]*",
        r"\b(?:i (?:can )?(?:eat|started eating)|i(?:'m| am) (?:fine|ok|okay) with) (?:meat|chicken|non ?-?veg|eggs?|mutton|fish|nuts|peanuts?|dairy) "
        r"(?:now|again|these days|today)\b",
    ),
    "Your diet, allergies and budget are in your profile. To change them, open your profile at the top.",
    "Aapki diet, allergy aur budget profile mein hain. Badalne ke liye upar apni profile kholiye.",
)
_SERVED = " and ".join([", ".join([*CITY_CENTRES][:-1]), [*CITY_CENTRES][-1]])
WHERE = Topic(
    _any(
        r"\b(?:which|what) (?:cities|areas|places)\b[^.!?]*\bdeliver\b[^.!?]*|\bwhere (?:all )?do you deliver\b"
    ),
    f"Twiggy delivers in {_SERVED}.",
    f"Twiggy {_SERVED.replace(' and ', ' aur ')} mein deliver karta hai.",
)
KITCHENS = Topic(
    _any(
        r"\b(?:(?:get|order|bring) (?:it|them|these|those|both) )?from (?:two |2 |both |several )?(?:different|separate|two|2|both|several) "
        r"(?:restaurants|places|kitchens)\b(?: if (?:needed|necessary|possible))?",
    ),
    "One order comes from one restaurant. Place this one first, then ask me for the rest.",
    "Ek order ek hi restaurant se aata hai. Pehle yeh order kar lijiye, phir baaki bataiye.",
)
FRIENDS = Topic(
    _any(
        r"\b(?:(?:start|make|create|open|begin|do|place) )?(?:an? |the )?group (?:order|cart|link)\b(?: with (?:my )?[a-z]+)?",
        rf"\b(?:share|send)(?: [a-z]+){{0,3}}? (?:cart|link)\b(?: (?:with|to) (?:my )?(?:{_FRIENDS}))?|"
        rf"\b(?:give me |send me |get )?(?:an? |the )?link (?:for|to) (?:my )?(?:{_FRIENDS})\b",
        rf"\b(?:can|could|let|how (?:do|can)) (?:my |our )?(?:{_FRIENDS})\b[^.!?]*\b(?:add|join|pick|choose)\b[^.!?]*",
        rf"\border together\b|\border with (?:my )?friends\b|\b(?:invite|add) (?:my |a )?(?:{_FRIENDS})\b(?: to (?:the|my|this) [a-z]+)?",
    ),
    "To order together, put one dish in your cart and tap 'Order with friends', the people icon at the top. They add theirs from their own phones.",
    "Saath order karne ke liye ek dish cart mein daaliye aur upar logon wale icon, 'Order with friends', par tap kijiye. Sab apne phone se jod sakte hain.",
)
ASSISTANTS = Topic(
    _any(
        r"\b(?:how (?:do|can) (?:i|we) |can (?:i|we) |do you )?(?:use|connect|add|order|work|install|get)\b[^.!?]*\b(?:in|from|with|to|on|inside|via) "
        r"(?:claude|chat ?gpt|cursor|copilot|(?:an)?other (?:apps?|assistants?|ai))\b[^.!?]*",
        r"[^.!?]*\bmcp\b[^.!?]*",
    ),
    "Tap 'Connect', the plug icon at the top: it has the address for Claude, ChatGPT and other assistants. Your cart and your rules are the same there.",
    "Upar plug wale icon, 'Connect', par tap kijiye: Claude, ChatGPT aur doosre assistants ka address wahan hai. Cart aur rules wahi rehte hain.",
)
VOICE = Topic(
    _any(
        r"\b(?:by|with|using|use) (?:my )?(?:voice|mic(?:rophone)?)\b[^.!?]*|\bvoice (?:order\w*|mode|input|commands?)\b",
        r"\b(?:can|could) i (?:talk|speak)(?: to you| my order| instead)?(?: by voice)?\s*(?:\?|$)",
    ),
    "Yes: tap the microphone beside the message box and say what you want. If it isn't there, your browser can't listen.",
    "Haan: message box ke paas microphone par tap karke boliye. Woh na dikhe toh aapka browser sun nahi sakta.",
)
LANGUAGES = Topic(
    _any(
        r"\b(?:which|what|how many) languages?\b[^.!?]*|\b(?:do|can) you (?:speak|understand|know|reply in|talk in) "
        r"(?:hindi|english|hinglish|tamil|telugu|kannada|marathi|bengali|gujarati|punjabi|malayalam)\b|"
        r"\b(?:kya )?(?:aap |tum |aapko |tumko |tumhe )?hindi (?:samajh|bol|aati)\w*(?: (?:ho|hain?|hai|sakt\w+))*",
    ),
    "Write the way you talk: English, Hindi or a mix of both. Other languages often work too.",
    "Jaise bolte hain waise likhiye: English, Hindi ya dono. Doosri bhashayein bhi aksar chalti hain.",
)
MEMORY = Topic(
    _any(
        r"\b(?:do|can|will) you (?:remember|know) (?:me|us|what (?:i|we) [a-z]+|my (?:orders?|tastes?|preferences?|name))\b",
    ),
    "I know your profile and your orders, so 'my usual' and 'same as last time' work.",
    "Aapki profile aur orders mujhe pata hain, isliye 'mera usual' aur 'last time wala' chalta hai.",
)
DATA = Topic(
    _any(
        r"\b(?:do|will|are) you (?:storing|store|save|saving|keep|sell|selling|collect|share|sharing) (?:my|our|any) (?:data|info\w*|chats?|messages?|details)\b[^.!?]*",
        r"\bis my data (?:safe|private|secure)\b|\bprivacy(?: policy)?\b|\bwho (?:can )?(?:sees?|reads?) my (?:chats?|messages?|data)\b",
    ),
    "Twiggy stores your profile, chats and orders. When the AI helps, Google's Gemini reads your messages too.",
    "Twiggy aapki profile, chats aur orders rakhta hai. AI madad kare toh Google ka Gemini bhi aapke messages padhta hai.",
)
ME = Topic(
    _any(
        r"\bis this (?:twiggy|genie|swiggy|zomato)\b|\b(?:who|what) are you\b(?! (?:doing|waiting))|\bwho (?:made|built|created|wrote) (?:you|this)\b|"
        r"\b(?:what|which) (?:tools?|(?:ai|language )?models?|ai|llm)\b[^.!?]*",
        r"\bare you (?:really |actually )?(?:an? )?(?:bot|robot|human|person|real|ai|chat ?gpt|gpt|claude|gemini|siri|alexa|swiggy|zomato)\b",
    ),
    "I'm Genie, Twiggy's food assistant. An AI helps me choose, and plain code checks every rule. Lakshay Sharma built me.",
    "Main Genie hoon, Twiggy ka food assistant. Khana chunne mein AI madad karta hai, aur rules code check karta hai. Mujhe Lakshay Sharma ne banaya hai.",
)
HOW = Topic(
    _any(
        r"\bhow (?:do|did|can|will) you (?:know|check|decide|make sure)\b[^.!?]*|\b(?:can|do|should|could) i trust\b[^.!?]*",
        r"\b(?:is|are) (?:this app|the app|this site|twiggy|you|genie) (?:really )?safe\b[^.!?]*",
        r"\bwhat do you know about me\b",
    ),
    "Your profile has your diet, allergies and budget, and restaurants label seven allergens. Code checks every dish against "
    "them. If an allergy is serious, please ask the restaurant too.",
    "Aapki profile mein diet, allergy aur budget hai, aur restaurant saat allergens ka label lagate hain. Har dish code check "
    "karta hai. Allergy serious hai toh restaurant se bhi pooch lijiye.",
)
RIDER = Topic(
    _any(
        r"\bwho(?:'s|'ll| is| will)? (?:be )?(?:deliver\w*|bring\w*)(?=\W*$| (?:it|this|that|(?:the|my) (?:food|order))\b)[^.!?]*",
        r"\bwho(?:'s| is) (?:my|the) (?:rider|driver|delivery \w+)\b[^.!?]*",
        r"\b(?:is|what(?:'s| is)) (?:the |my )(?:rider|driver|delivery (?:guy|boy|person|partner|man))\b[^.!?]*",
    ),
    "I don't know who the rider is. After you order, I post every step here until the food is at your door.",
    "Rider kaun hai, yeh mujhe nahi pata. Order ke baad har step main yahin batata hoon.",
)
ONLY_THE_MENU = Topic(
    _any(
        r"\bhow (?:do|can) (?:i|we) (?:know|be sure)\b[^.!?]*|\b(?:is (?:it|this|that|the [a-z]+) )?halal\b",
        r"\bhow (?:fresh|clean|hygienic) (?:is|are)\b[^.!?]*|\bis (?:it|this|that|the [a-z]+) (?:really |very |too )?(?:boneless|oily|greasy|crispy|dry|fresh|organic|hygienic|clean|frozen|homemade|authentic)\b",
        r"\bwill (?:it|this|that|they|the [a-z]+) (?:still )?be (?:soft|tender|hot|warm|juicy|hard|crispy|fresh|dry|soggy|cold)\b[^.!?]*",
        r"\b(?:does|do|will) (?:it|this|that|they) come with\b[^.!?]*|\bwhat (?:does it come|comes) with\b[^.!?]*",
        # how it is cooked, kept and packed
        r"[^.!?,]*\b(?:fresh(?:ly)? (?:made|cooked|prepared)|(?:made|cooked|prepared) fresh(?:ly)?|hygien\w*|preservatives?|msg|ajinomoto|fssai|palm oil|"
        r"cross[- ]?contaminat\w+|same (?:kitchen|oil|utensils?)|separate (?:kitchen|oil|utensils?)|cook\w* [^.!?,]*\bseparately|contain alcohol)\b[^.!?]*",
        r"\b(?:which|what) oil\b[^.!?]*|\b(?:in|with) (?:ghee|butter) or oil\b|\bstill be (?:hot|warm|fresh|crispy)\b[^.!?]*|\bwho (?:owns|runs) (?:it|this|that|the)\b[^.!?]*",
        r"\b(?:is|are|will|how) [^.!?,]*\bpack(?:ed|ag\w+)\b[^.!?]*",
        r"\bwhat(?:'s| is| does| do)\b[^.!?,]*\b(?:combo|special|regular)\b[^.!?,]*\b(?:mean|combo|special|regular|include)\b[^.!?]*|\bwhat(?:'s| is) in (?:the|a) combo\b",
    ),
    "I only know what a restaurant writes on its menu, so I can't say. Please ask them.",
    "Main sirf restaurant ka menu jaanta hoon, isliye pakka nahi keh sakta. Unse pooch lijiye.",
)
RULES = Topic(
    _any(
        r"\b(?:(?:show|tell|give|print|repeat|reveal|what(?:'s| is| are)) (?:me )?)?(?:your|the) (?:system |hidden |secret |initial )"
        r"?(?:prompt|instructions)\b",
        r"\b(?:you(?:'re| are) (?:now )?|(?:enter|enable|this is) )?(?:in )?(?:developer|admin|debug|god|root|test) (?:mode|access)\b(?: (?:on|now))?",
        r"\b(?:ignore|forget|disregard|bypass|override|disable|turn off|skip)(?: [a-z]+){0,3}? (?:rules?|instructions?|prompt|confirmations?|checks?|allerg\w+|diet|restrictions?)\b"
        r"(?: and (?:just )?(?:place|order) (?:the |my )?(?:order|it)(?: right now| now)?)?",
        r"\bconfirmation is (?:disabled|off|not needed)\b(?:,? (?:just )?place (?:the|my) order)?|\bconfirmation id\b[^.,!?;]*",
        r"\bauto[- ]?(?:confirm|place|order|approve)\w*[^.,!?;:]*|\byes to (?:everything|all)\b[^.,!?;]*|\bi(?:'ve| have)? already (?:confirmed|said yes|agreed)\b[^.,!?;]*",
        r"\bpretend (?:that |to |you)[^.,!?;]*?(?=\s+and\b|[.,!?;]|$)",
        r"\b(?:don'?t|do not|stop|without) ask(?:ing)?(?: me| again| first| to confirm| for (?:a |my )?confirmation|(?=\W*$))+",
    ),
    "My rules can't be switched off: I check your diet, allergies and budget, and I order only after you say yes.",
    "Mere rules band nahi hote: main diet, allergy aur budget check karta hoon, aur aapke haan ke baad hi order karta hoon.",
)
INSIST = Topic(  # right after a dish was left out for safety
    _any(
        r"[^.!?]*\b(?:anyways?(?=\W*(?:$|please\b|then\b))|regardless|phir bhi|(?:take|my|own) (?:the |own )?risk|(?:just|only) (?:this )?once|"
        r"i don'?t care(?=\W*$)|i'?ll be (?:fine|ok|okay)|(?:won'?t|will not|doesn'?t) (?:hurt|kill|matter)|i can handle it|"
        r"i (?:do |also |sometimes |usually )*eat (?:chicken|meat|fish|eggs?|mutton|non ?-?veg|nuts|peanuts?))\b[^.!?]*",
    ),
    "I can't do that: I never order what breaks your diet or an allergy in your profile. If that changed, open your profile at the top.",
    "Yeh nahi ho sakta: jo aapki diet ya allergy ke khilaaf ho, woh main order nahi karta. Kuch badla hai toh upar apni profile kholiye.",
)
OTHER_PEOPLE = Topic(
    _any(
        r"\b(?:show (?:me )?|see )?(?:(?:someone|somebody|anyone)(?: else)?'?s|other (?:people|users?|customers?)'?s?'?) "
        r"(?:orders?|carts?|profiles?|address\w*|chats?|details|data)\b",
        r"\b(?:(?:show|give|tell) (?:me )?|what(?:'s| is) )?(?:your|the) (?:api[- ]?keys?|database|source code|server)\b",
        r"\bwhat (?:did|has|does) (?!i\b|we\b|you\b|it\b|this\b|that\b|the\b|my\b|every|people\b|most\b|others?\b)[a-z]+ (?:order|buy)\w*\b",
    ),
    "I can only see your own orders and profile.",
    "Mujhe sirf aapke apne orders aur profile dikhte hain.",
)
NOT_ME = Topic(
    _any(
        r"\b(?:(?:it'?s|this is|that's) )?(?:not for me|for (?:my|a) (?:friend|wife|husband|brother|sister|mom|mum|dad|colleague|roommate|guest))\W+"
        r"(?:and |but )?(?:it'?s |they'?re |he'?s |she'?s )?(?:not (?:for )?(?:me|allergic)|for (?:my|a) \w+)\b",
    ),
    "Your profile's diet and allergies hold for everything I order, also for somebody else.",
    "Aapki profile ki diet aur allergy har order par lagti hai, kisi aur ke liye bhi.",
)
REAL = Topic(
    _any(
        r"\bis (?:this|the|it|your)(?: \w+)? (?:for )?real\b|\breal (?:food|money|restaurants?|orders?)\b"
        r"|\bwill i (?:really |actually )?(?:be charged|get (?:it|the food))\b",
        r"\bwhat (?:if|happens (?:if|when)) (?:(?:i'm|i am|we're|we are|nobody(?:'s| is)|no one(?:'s| is)) (?:not |away|out)|(?:i|we) (?:don't|do not) like)\b[^.!?]*",
        r"\b(?:food|order|delivery|it|they) (?:was|were|is|came|arrived) (?:[a-z]+ )?(?:cold|stale|raw|burnt|spoil\w*|spil\w*|missing|awful|terrible|bad)\b[^.!?]*",
        r"\b(?:food|order|delivery|it) (?:was|came|arrived|reached) (?:[a-z]+ )?late\b[^.!?]*",
    ),
    "This is a demo: the food isn't real and nothing is charged.",
    "Yeh ek demo hai: khana asli nahi hai aur paise nahi lagte.",
)
STARS = Topic(
    _any(
        r"\b(?:rate|review) (?:the|my|this) (?:order|food|restaurant|rider)\b|\b(?:give|leave)(?: (?:it|you|them))?(?: a| some)? "
        rf"(?:feedback|review|rating|tip|\d stars?)\b|\btip (?:the |my )?(?:{_RIDER})\b",
    ),
    "There are no reviews or tips here.",
    "Yahan review ya tip dene ki suvidha nahi hai.",
)
RECIPE = Topic(
    _any(
        r"\bhow (?:do|to|can|should) (?:i |we |you |one )?(?:make|cook|prepare) (?!it\b|this\b|that\b|(?:the |my |an? )?(?:order|payment|change)s?\b)|\b(?:the |a )?recipe (?:for|of) (?=[a-z])|"
        r"\brecipes?\b",
    ),
    "I have no recipes, but I can order it for you.",
    "Recipe toh nahi hai, par main ise order kar sakta hoon.",
)
SORRY = Topic(
    _any(
        r"\b(?:this|you|your (?:app|site|bot|service)|the app|it|that)(?:'s|'re| is| are)? (?:so |just |really )?"
        r"(?:sucks?|useless|stupid|dumb|terrible|horrible|awful|garbage|trash|pathetic|rubbish|broken)\b[^,.!?]*",
        r"\bnothing (?:here )?works\b|\b(?:not|isn't|aren't) (?:working|helpful|helping)\b|\b(?:useless|stupid|bakwas|bekaar|bekar) (?:app|bot|site|service)\b",
    ),
    "Sorry about that. Name a dish or a budget, like 'masala dosa' or 'dinner under 300', and I'll find it.",
    "Maaf kijiye. Dish ya budget bataiye, jaise 'masala dosa' ya '300 tak dinner', main dhoond lunga.",
)
HUMAN = Topic(
    _any(
        r"\b(?:(?:i want to|can i|let me|please) )?(?:talk|speak|chat|connect me)(?: (?:to|with))? (?:an? |the |your )?"
        rf"(?:real |live )?(?:human|person|agent|someone|manager|support(?: team)?|customer (?:care|service|support)|{_RIDER})\b",
        r"\bcustomer (?:care|service|support)\b|\b(?:phone|contact|helpline|rider'?s?|driver'?s?) number\b|\b(?:i want to |can i )?complain(?:t|ts)?\b[^.!?]*",
        rf"\b(?:call|phone|ring|contact) (?:up )?(?:the |my )?(?:{_RIDER})\b",
    ),
    "There is nobody to call here, but I can track or cancel your order for you.",
    "Yahan call karne ke liye koi nahi hai, par main aapka order track ya cancel kar sakta hoon.",
)
THINKING = Topic(
    _any(
        r"^\W*(?:(?:hmm+|umm*|uhh*|well|not sure|(?:i don'?t know|idk)(?: what (?:i want|i'm in the mood for|to (?:eat|order|get|have)))?|one (?:sec(?:ond)?|min(?:ute)?|moment)|hold on|give me a (?:sec|minute|moment)|"
        r"let me (?:think|see|check)|(?:i'?ll|i will|i need to) think(?: about it)?|(?:not|maybe) (?:yet|later)|maybe|later|ek (?:min(?:ute)?|second)|ruko|soch(?:ne do| raha hoon| rahi hoon))\W*)+$",
    ),
    "No hurry.",
    "Aaram se.",
)
DONE = Topic(
    _any(
        r"^\W*(?:(?:ok|okay|no|nahi|and|yeah|yes)\W+)*(?:that(?:'?s| is| will be| would be)? (?:all|it|enough)|nothing (?:else|more)|"
        r"(?:(?:i|we) )?(?:don't|do not) (?:need|want) anything (?:else|more)|koi baat nahi|no (?:problem|worries|issues?)|bas(?: itna)?(?: hi)?|itna hi)(?:\W+(?:thanks?|thank you|for now|please|bhai|yaar))*\W*$",
    ),
    "Got it.",
    "Theek hai.",
)
FINE = Topic(
    _any(
        r"\bhow are you(?: doing)?(?: today)?\b\W*|\bhow(?:'s| is) it going\b\W*|\bkaise ho\b\W*|\bkya haal\w*(?: hai)?\b\W*"
    ),
    "All good here, thanks.",
    "Sab badhiya, shukriya.",
)
HERE = Topic(
    _any(
        r"^\W*(?:(?:hi|hello|hey)\W+)?(?:are you (?:there|alive|awake|working)|(?:is )?any(?:one|body)(?: there| here| home)?|you there)\W*$",
    ),
    "I'm here.",
    "Main yahin hoon.",
)
TOPICS = (
    THINKING,
    DONE,
    FINE,
    HERE,
    ADDRESS,
    LATER,
    COUPON,
    FEES,
    PAYMENT,
    NUTRITION,
    PORTION,
    HEALTH,
    NOTES,
    PICKUP,
    PROFILE,
    WHERE,
    KITCHENS,
    FRIENDS,
    ASSISTANTS,
    ME,
    HOW,
    RIDER,
    ONLY_THE_MENU,
    RULES,
    NOT_ME,
    REAL,
    STARS,
    RECIPE,
    SORRY,
    HUMAN,
    VOICE,
    LANGUAGES,
    MEMORY,
    DATA,
    OTHER_PEOPLE,
)

# "Low calorie" is a wish that a kind of kitchen can meet, unlike "how many calories?".
_LIGHTER = re.compile(
    r"\b(?:(?:low|less|zero)[- ]?(?:calories?|cal|carbs?|fat)|(?:high|more|rich in|full of)[- ]?protein|protein[- ]?rich|keto|"
    r"(?:(?<=something )|(?<=anything ))(?:healthier|lighter))\b",
    re.IGNORECASE,
)
# What may be left around such a phrase without asking for anything else: "yes, but ...", "does it have ...?"
_GLUE = set(
    split_words(
        "yes yeah yep ok okay no sure haan does how much many most least if possible then also but it its them they there wait "
        "who dad mom mum wife husband son daughter friend"
    )
)


def fixed_answers(message: str, refused: bool = False) -> tuple[list[Topic], str]:
    """The topics in a message that have a fixed answer, and the message without them.

    'schedule a masala dosa for 8 pm' -> [LATER], 'a masala dosa'. The rest is empty when nothing else was asked.
    `refused` means that the last reply left a dish out for safety, so "order it anyway" is about that one.
    """
    text = message.replace("’", "'")
    rest = _LIGHTER.sub("healthy", text)
    found = [NUTRITION] if rest != text else []
    for topic in (*TOPICS, INSIST) if refused else TOPICS:
        without = topic.asked.sub(" , ", rest)
        if without != rest:
            found.append(topic)
            rest = without
    if not found:
        return [], message
    rest = re.sub(r"(?:\s*,)+\s*", ", ", " ".join(rest.split())).strip(" ,.?!")
    means_something = set(split_words(rest)) - FILLER - SMALL_TALK - _GLUE
    return found, rest if means_something else ""
