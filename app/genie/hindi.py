"""Hindi typed in Devanagari, brought to the Latin letters that the rules in `words.py` read.

Only words that matter for an order are listed: yes and no, limits, food rules, and what is on the menus. A word
that is not here stays as it was typed, and the model can still read it.
"""

import re
import unicodedata

_PAIRS = """
    हां haan  जी ji  ठीक theek  नहीं nahi  नही nahi  मत mat  रद्द cancel  कैंसल cancel  कैंसिल cancel
    के ke  का ka  की ki  को ko  में mein  से se  अंदर andar  अन्दर andar  नीचे neeche  तक tak  कम kam  ज्यादा zyada
    रुपये rupaye  रुपए rupaye  रूपये rupaye  मिनट minute  घंटे ghante  आधे aadhe
    एक ek  दो do  तीन teen  चार char  पांच paanch  प्लेट plate
    मैं main  हूं hoon  है hai  मुझे mujhe  मुझको mujhko  चाहिए chahiye  चाहिये chahiye  कुछ kuch  और aur  भी bhi  भाई bhai
    खाना khana  भूख bhook  लगी lagi  भेजो bhejo  भेज bhej  मंगवाओ mangwao  मंगाओ mangao  कर kar  करो karo  दीजिए dedo
    ऑर्डर order  आर्डर order  कहां kahan  हटा hata  हटाओ hatao  बदल badal  वाला wala  वाली wali  कल kal  वही wahi  अभी abhi

    शाकाहारी vegetarian  वेज veg  जैन jain  वीगन vegan  एलर्जी allergy  बिना bina
    मूंगफली peanut  दूध milk  दही curd  मक्खन butter  घी ghee  अंडा egg  अंडे egg  काजू cashew  बादाम almond  मेवे nuts
    झींगा prawn  केकड़ा crab  सोया soya  गेहूं wheat  मैदा maida  ग्लूटेन gluten  प्याज onion  लहसुन garlic  सरसों mustard
    तीखा teekha  मसालेदार spicy  मिर्च mirch  मीठा meetha  हल्का light

    डोसा dosa  मसाला masala  इडली idli  सांभर sambar  वडा vada  बिरयानी biryani  पनीर paneer  दाल dal  मखनी makhani
    पाव pav  भाजी bhaji  पानी pani  पूरी puri  छोले chole  भटूरे bhature  पराठा paratha  आलू aloo  चावल rice
    गुलाब gulab  जामुन jamun  थाली thali  नूडल्स noodles  चाट chaat  रोल roll  टिक्का tikka  बटर butter  करी curry
    खिचडी khichdi  उपमा upma  चिकन chicken  मटन mutton  मछली fish  मंचूरियन manchurian  फ्राइड fried  राइस rice
""".split()

# The same word is typed in several ways: हाँ and हां, प्याज़ and प्याज. All of them are looked up in one form.
_ONE_FORM = str.maketrans({"ँ": "ं", "़": None, "।": ".", **{chr(0x966 + n): str(n) for n in range(10)}})


def _plain(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_ONE_FORM)


_WORDS = {_plain(hindi): latin for hindi, latin in zip(_PAIRS[::2], _PAIRS[1::2], strict=True)}
_WORD = re.compile(r"[\u0900-\u0963\u0970-\u097f]+")


def to_latin(message: str) -> str:
    """'मुझे ३०० के अंदर कुछ तीखा चाहिए' -> 'mujhe 300 ke andar kuch teekha chahiye'"""
    if not _WORD.search(message):
        return message
    return _WORD.sub(lambda word: _WORDS.get(word[0], word[0]), _plain(message))
