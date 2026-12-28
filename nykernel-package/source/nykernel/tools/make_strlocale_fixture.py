#!/usr/bin/env python3
"""Build `userprog/classes_strlocale.dex`.

Proves Java locale-sensitive case conversion and the synthetic `java.util.Locale`:

    Lnyrqis/apk/StrLocaleFlow;
        turkishLowerDotless()I      "I".toLowerCase(tr) == U+0131
        turkishUpperDotted()I       "i".toUpperCase(tr) == U+0130
        turkishLowerDotted()I       U+0130.toLowerCase(tr) == "i"
        turkishUpperDotless()I      U+0131.toUpperCase(tr) == "I"
        turkishWordLower()I         "TITLE".toLowerCase(tr) == "t\u0131tle"
        turkishWordUpper()I         "istanbul".toUpperCase(tr) == "\u0130STANBUL"
        turkishLowerDotAbove()I     "I\u0307".toLowerCase(tr) == "i"
        azeriLowerDotless()I        "I".toLowerCase(az) == U+0131
        azeriUpperDotted()I         "i".toUpperCase(az) == U+0130
        greekFinalSigmaEnd()I       "\u039f\u03a3".toLowerCase(el) == "\u03bf\u03c2"
        greekFinalSigmaMiddle()I    "\u039f\u03a3\u0391".toLowerCase(el) == "\u03bf\u03c3\u03b1"
        greekSigmaAlone()I          "\u03a3".toLowerCase(el) == "\u03c3"
        greekDoubleSigma()I         "\u03a3\u03a3".toLowerCase(el) == "\u03c3\u03c2"
        greekSigmaPunct()I          "\u039f\u03a3.".toLowerCase(el) == "\u03bf\u03c2."
        greekUpper()I               "\u03bf\u03c2".toUpperCase(el) == "\u039f\u03a3"
        lithuanianLowerIDot()I      "I\u0301".toLowerCase(lt) == "i\u0307\u0301"
        lithuanianLowerJDot()I      "J\u0300".toLowerCase(lt) == "j\u0307\u0300"
        lithuanianLowerIgrave()I    "\u00cc".toLowerCase(lt) == "i\u0307\u0300"
        lithuanianLowerPlain()I     "I".toLowerCase(lt) == "i"
        rootLowerI()I               "I".toLowerCase(Locale.ROOT) == "i"
        usUpperSharp()I             "Stra\u00dfe".toUpperCase(Locale.US) == "STRASSE"
        englishLower()I             "Hello".toLowerCase(Locale.ENGLISH) == "hello"
        localeTagParsing()I         forLanguageTag("tr-TR") fields and toString/toLanguageTag
        localeConstructorRegion()I  new Locale("el","GR") fields and toString
        localeConstructorLanguage()I new Locale("az") fields
        localeDefault()I            Locale.getDefault().getLanguage() == "en"
        localeEquals()I             forLanguageTag("tr-TR").equals(new Locale("tr","TR"))
        localeRootNotEqual()I        Locale.ROOT.equals(Locale.US) == 0
        localeEmptyTag()I           forLanguageTag("").equals(Locale.ROOT)
        localeRootLanguageEmpty()I  Locale.ROOT.getLanguage().equals("")
        localeInvalidTag()I         forLanguageTag("!").getLanguage().equals("und")
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strlocale.dex"

EXPECTED_SHA256 = "096e61282b4213ca0e5f4acd89af38ae54679dd19ebef015ce2da3d19516f31c"
EXPECTED_SIZE = 4392

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
LOCALE = b"Ljava/util/Locale;"
BUILDER = b"Ljava/lang/StringBuilder;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/StrLocaleFlow;"
SOURCE = b"StrLocaleFlow.java"


def uleb(value):
    return dexfix.uleb128(value)


def sleb(value):
    out = bytearray()
    more = True
    while more:
        byte = value & 0x7F
        value >>= 7
        if (value == 0 and (byte & 0x40) == 0) or (value == -1 and (byte & 0x40) != 0):
            more = False
        else:
            byte |= 0x80
        out.append(byte)
    return bytes(out)


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def invoke(opcode, regs, method_idx):
    count = len(regs)
    assert 0 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = opcode | (count << 12) | (g << 8)
    unit1 = method_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def encode_handler(catches, catch_all):
    size = len(catches) if catch_all is None else -len(catches)
    out = bytearray(sleb(size))
    for type_idx, addr in catches:
        out += uleb(type_idx) + uleb(addr)
    if catch_all is not None:
        out += uleb(catch_all)
    return bytes(out)


def code_item(units, regs, ins, outs, tries=()):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, len(tries), 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    if tries:
        if insns_size % 2 == 1:
            item += b"\x00\x00"
        handlers_blob = bytearray()
        offsets = []
        for _start, _count, catches, catch_all in tries:
            offsets.append(len(handlers_blob))
            handlers_blob += encode_handler(catches, catch_all)
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def build_dex() -> bytes:
    flow_methods = [
        b"turkishLowerDotless",
        b"turkishUpperDotted",
        b"turkishLowerDotted",
        b"turkishUpperDotless",
        b"turkishWordLower",
        b"turkishWordUpper",
        b"turkishLowerDotAbove",
        b"azeriLowerDotless",
        b"azeriUpperDotted",
        b"greekFinalSigmaEnd",
        b"greekFinalSigmaMiddle",
        b"greekSigmaAlone",
        b"greekDoubleSigma",
        b"greekSigmaPunct",
        b"greekUpper",
        b"lithuanianLowerIDot",
        b"lithuanianLowerJDot",
        b"lithuanianLowerIgrave",
        b"lithuanianLowerPlain",
        b"rootLowerI",
        b"usUpperSharp",
        b"englishLower",
        b"localeTagParsing",
        b"localeConstructorRegion",
        b"localeConstructorLanguage",
        b"localeDefault",
        b"localeEquals",
        b"localeRootNotEqual",
        b"localeEmptyTag",
        b"localeRootLanguageEmpty",
        b"localeInvalidTag",
    ]
    turkish_lower_dotless = "\u0131".encode("utf-8")
    turkish_upper_dotted = "\u0130".encode("utf-8")
    turkish_lower_dotted = "\u0130".encode("utf-8")
    turkish_upper_dotless = "\u0131".encode("utf-8")
    turkish_word_lower = "t\u0131tle".encode("utf-8")
    turkish_word_upper = "\u0130STANBUL".encode("utf-8")
    turkish_dot_above = "I\u0307".encode("utf-8")
    greek_upper_sigma = "\u039f\u03a3".encode("utf-8")
    greek_final = "\u03bf\u03c2".encode("utf-8")
    greek_middle_in = "\u039f\u03a3\u0391".encode("utf-8")
    greek_middle_out = "\u03bf\u03c3\u03b1".encode("utf-8")
    greek_sigma = "\u03a3".encode("utf-8")
    greek_lower_sigma = "\u03c3".encode("utf-8")
    greek_double_in = "\u03a3\u03a3".encode("utf-8")
    greek_double_out = "\u03c3\u03c2".encode("utf-8")
    greek_punct_in = "\u039f\u03a3.".encode("utf-8")
    greek_punct_out = "\u03bf\u03c2.".encode("utf-8")
    greek_upper_in = "\u03bf\u03c2".encode("utf-8")
    greek_upper_out = "\u039f\u03a3".encode("utf-8")
    lith_i_in = "I\u0301".encode("utf-8")
    lith_i_out = "i\u0307\u0301".encode("utf-8")
    lith_j_in = "J\u0300".encode("utf-8")
    lith_j_out = "j\u0307\u0300".encode("utf-8")
    lith_igrave_in = "\u00cc".encode("utf-8")
    lith_igrave_out = "i\u0307\u0300".encode("utf-8")
    strasse_lower = "Stra\u00dfe".encode("utf-8")
    strings = [
        OBJECT,
        STRING,
        LOCALE,
        FLOW,
        SOURCE,
        b"<init>",
        b"equals",
        b"toUpperCase",
        b"toLowerCase",
        b"forLanguageTag",
        b"getDefault",
        b"getLanguage",
        b"getCountry",
        b"toString",
        b"toLanguageTag",
        b"ROOT",
        b"US",
        b"ENGLISH",
        b"tr",
        b"tr-TR",
        b"tr_TR",
        b"el",
        b"el-GR",
        b"el_GR",
        b"GR",
        b"TR",
        b"lt",
        b"az",
        b"en-US",
        b"en",
        b"",
        b"!",
        b"und",
        b"I",
        b"V",
        b"Z",
        b"L",
        b"VL",
        b"VLL",
        b"LL",
        b"ZL",
        b"i",
        turkish_lower_dotless,
        turkish_upper_dotted,
        turkish_lower_dotted,
        turkish_upper_dotless,
        b"TITLE",
        turkish_word_lower,
        b"istanbul",
        turkish_word_upper,
        turkish_dot_above,
        greek_upper_sigma,
        greek_final,
        greek_middle_in,
        greek_middle_out,
        greek_sigma,
        greek_lower_sigma,
        greek_double_in,
        greek_double_out,
        greek_punct_in,
        greek_punct_out,
        greek_upper_in,
        greek_upper_out,
        lith_i_in,
        lith_i_out,
        lith_j_in,
        lith_j_out,
        lith_igrave_in,
        lith_igrave_out,
        strasse_lower,
        b"STRASSE",
        b"Hello",
        b"hello",
    ]
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, LOCALE, FLOW, b"I", b"V", b"Z"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    init_string = (b"V", (STRING,))
    init_string2 = (b"V", (STRING, STRING))
    int_void = (b"I", ())
    tostring_proto = (STRING, ())
    equals_proto = (b"Z", (OBJECT,))
    for_tag = (LOCALE, (STRING,))
    get_default = (LOCALE, ())
    upper_loc = (STRING, (LOCALE,))
    lower_loc = upper_loc
    protos = [
        init_void,
        init_string,
        init_string2,
        int_void,
        tostring_proto,
        equals_proto,
        for_tag,
        get_default,
        upper_loc,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"equals", equals_proto),
        (STRING, b"toUpperCase", upper_loc),
        (STRING, b"toLowerCase", lower_loc),
        (LOCALE, b"<init>", init_string),
        (LOCALE, b"<init>", init_string2),
        (LOCALE, b"forLanguageTag", for_tag),
        (LOCALE, b"getDefault", get_default),
        (LOCALE, b"getLanguage", tostring_proto),
        (LOCALE, b"getCountry", tostring_proto),
        (LOCALE, b"toString", tostring_proto),
        (LOCALE, b"toLanguageTag", tostring_proto),
        (LOCALE, b"equals", equals_proto),
    ]
    method_defs += [(FLOW, name, int_void) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    field_defs = [
        (LOCALE, b"ROOT", LOCALE),
        (LOCALE, b"US", LOCALE),
        (LOCALE, b"ENGLISH", LOCALE),
    ]
    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name): i for i, (cls, name, _type) in enumerate(field_defs)}

    S_EQUALS = (STRING, b"equals", equals_proto)
    L_FOR_TAG = (LOCALE, b"forLanguageTag", for_tag)
    L_GET_DEFAULT = (LOCALE, b"getDefault", get_default)
    L_INIT1 = (LOCALE, b"<init>", init_string)
    L_INIT2 = (LOCALE, b"<init>", init_string2)
    L_GET_LANG = (LOCALE, b"getLanguage", tostring_proto)
    L_GET_COUNTRY = (LOCALE, b"getCountry", tostring_proto)
    L_TOSTRING = (LOCALE, b"toString", tostring_proto)
    L_TO_TAG = (LOCALE, b"toLanguageTag", tostring_proto)
    L_EQUALS = (LOCALE, b"equals", equals_proto)
    S_UP_LOC = (STRING, b"toUpperCase", upper_loc)
    S_LOW_LOC = (STRING, b"toLowerCase", lower_loc)

    def sget_object(reg, field_idx):
        return [0x62 | (reg << 8), field_idx & 0xFFFF]

    def and_int(dst, left, right):
        return [0x95 | (dst << 8), left | (right << 8)]

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def locale_for_tag_setup(reg, tag):
        return (
            const_string(reg, S[tag])
            + invoke(0x71, [reg], M[L_FOR_TAG])
            + move_result_object(reg)
        )

    def locale_ctor1_setup(reg, scratch, tag):
        return (
            new_instance(reg, T[LOCALE])
            + const_string(scratch, S[tag])
            + invoke(0x70, [reg, scratch], M[L_INIT1])
        )

    def locale_ctor2_setup(reg, scratch1, scratch2, language, country):
        return (
            new_instance(reg, T[LOCALE])
            + const_string(scratch1, S[language])
            + const_string(scratch2, S[country])
            + invoke(0x70, [reg, scratch1, scratch2], M[L_INIT2])
        )

    def units_case(text, setup, upper, expected):
        units = const_string(0, S[text])
        units += setup(1, 2)
        units += invoke(0x6E, [0, 1], M[S_UP_LOC if upper else S_LOW_LOC])
        units += move_result_object(3)
        units += const_string(4, S[expected])
        units += invoke(0x6E, [3, 4], M[S_EQUALS])
        units += move_result(5) + ret(5)
        return units, 6, 0, 2, ()

    def case_tag(text, tag, upper, expected):
        return units_case(text, lambda loc, scratch: locale_for_tag_setup(loc, tag), upper, expected)

    def case_ctor(text, language, upper, expected):
        return units_case(
            text,
            lambda loc, scratch: locale_ctor1_setup(loc, scratch, language),
            upper,
            expected,
        )

    def case_static(text, field_name, upper, expected):
        return units_case(
            text,
            lambda loc, scratch: sget_object(loc, F[(LOCALE, field_name)]),
            upper,
            expected,
        )

    def units_locale_tag_parsing():
        units = locale_for_tag_setup(1, b"tr-TR")
        units += invoke(0x6E, [1], M[L_GET_LANG]) + move_result_object(2)
        units += const_string(3, S[b"tr"])
        units += invoke(0x6E, [2, 3], M[S_EQUALS]) + move_result(4)
        units += invoke(0x6E, [1], M[L_GET_COUNTRY]) + move_result_object(5)
        units += const_string(6, S[b"TR"])
        units += invoke(0x6E, [5, 6], M[S_EQUALS]) + move_result(7)
        units += invoke(0x6E, [1], M[L_TOSTRING]) + move_result_object(8)
        units += const_string(9, S[b"tr_TR"])
        units += invoke(0x6E, [8, 9], M[S_EQUALS]) + move_result(10)
        units += invoke(0x6E, [1], M[L_TO_TAG]) + move_result_object(11)
        units += const_string(12, S[b"tr-TR"])
        units += invoke(0x6E, [11, 12], M[S_EQUALS]) + move_result(13)
        units += and_int(14, 4, 7)
        units += and_int(14, 14, 10)
        units += and_int(14, 14, 13)
        units += ret(14)
        return units, 15, 0, 2, ()

    def units_locale_ctor_region():
        units = locale_ctor2_setup(0, 1, 2, b"el", b"GR")
        units += invoke(0x6E, [0], M[L_GET_LANG]) + move_result_object(3)
        units += const_string(4, S[b"el"])
        units += invoke(0x6E, [3, 4], M[S_EQUALS]) + move_result(5)
        units += invoke(0x6E, [0], M[L_GET_COUNTRY]) + move_result_object(6)
        units += const_string(7, S[b"GR"])
        units += invoke(0x6E, [6, 7], M[S_EQUALS]) + move_result(8)
        units += invoke(0x6E, [0], M[L_TOSTRING]) + move_result_object(9)
        units += const_string(10, S[b"el_GR"])
        units += invoke(0x6E, [9, 10], M[S_EQUALS]) + move_result(11)
        units += invoke(0x6E, [0], M[L_TO_TAG]) + move_result_object(12)
        units += const_string(13, S[b"el-GR"])
        units += invoke(0x6E, [12, 13], M[S_EQUALS]) + move_result(14)
        units += and_int(15, 5, 8)
        units += and_int(15, 15, 11)
        units += and_int(15, 15, 14)
        units += ret(15)
        return units, 16, 0, 3, ()

    def units_locale_ctor_language():
        units = locale_ctor1_setup(0, 1, b"az")
        units += invoke(0x6E, [0], M[L_GET_LANG]) + move_result_object(2)
        units += const_string(3, S[b"az"])
        units += invoke(0x6E, [2, 3], M[S_EQUALS]) + move_result(4)
        units += invoke(0x6E, [0], M[L_GET_COUNTRY]) + move_result_object(5)
        units += const_string(6, S[b""])
        units += invoke(0x6E, [5, 6], M[S_EQUALS]) + move_result(7)
        units += invoke(0x6E, [0], M[L_TOSTRING]) + move_result_object(8)
        units += const_string(9, S[b"az"])
        units += invoke(0x6E, [8, 9], M[S_EQUALS]) + move_result(10)
        units += invoke(0x6E, [0], M[L_TO_TAG]) + move_result_object(11)
        units += const_string(12, S[b"az"])
        units += invoke(0x6E, [11, 12], M[S_EQUALS]) + move_result(13)
        units += and_int(14, 4, 7)
        units += and_int(14, 14, 10)
        units += and_int(14, 14, 13)
        units += ret(14)
        return units, 15, 0, 2, ()

    def units_locale_default():
        units = invoke(0x71, [], M[L_GET_DEFAULT]) + move_result_object(0)
        units += invoke(0x6E, [0], M[L_GET_LANG]) + move_result_object(1)
        units += const_string(2, S[b"en"])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def units_locale_equals():
        units = locale_for_tag_setup(0, b"tr-TR")
        units += locale_ctor2_setup(1, 2, 3, b"tr", b"TR")
        units += invoke(0x6E, [0, 1], M[L_EQUALS]) + move_result(4) + ret(4)
        return units, 5, 0, 3, ()

    def units_locale_root_not_equal():
        units = sget_object(0, F[(LOCALE, b"ROOT")])
        units += sget_object(1, F[(LOCALE, b"US")])
        units += invoke(0x6E, [0, 1], M[L_EQUALS]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_locale_empty_tag():
        units = locale_for_tag_setup(0, b"")
        units += sget_object(1, F[(LOCALE, b"ROOT")])
        units += invoke(0x6E, [0, 1], M[L_EQUALS]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_locale_root_language_empty():
        units = sget_object(0, F[(LOCALE, b"ROOT")])
        units += invoke(0x6E, [0], M[L_GET_LANG]) + move_result_object(1)
        units += const_string(2, S[b""])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def units_locale_invalid_tag():
        units = locale_for_tag_setup(0, b"!")
        units += invoke(0x6E, [0], M[L_GET_LANG]) + move_result_object(1)
        units += const_string(2, S[b"und"])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"turkishLowerDotless"): lambda: case_tag(b"I", b"tr", False, turkish_lower_dotless),
        (FLOW, b"turkishUpperDotted"): lambda: case_tag(b"i", b"tr", True, turkish_upper_dotted),
        (FLOW, b"turkishLowerDotted"): lambda: case_tag(turkish_lower_dotted, b"tr", False, b"i"),
        (FLOW, b"turkishUpperDotless"): lambda: case_tag(turkish_upper_dotless, b"tr", True, b"I"),
        (FLOW, b"turkishWordLower"): lambda: case_tag(b"TITLE", b"tr", False, turkish_word_lower),
        (FLOW, b"turkishWordUpper"): lambda: case_tag(b"istanbul", b"tr", True, turkish_word_upper),
        (FLOW, b"turkishLowerDotAbove"): lambda: case_tag(turkish_dot_above, b"tr", False, b"i"),
        (FLOW, b"azeriLowerDotless"): lambda: case_tag(b"I", b"az", False, turkish_lower_dotless),
        (FLOW, b"azeriUpperDotted"): lambda: case_tag(b"i", b"az", True, turkish_upper_dotted),
        (FLOW, b"greekFinalSigmaEnd"): lambda: case_tag(greek_upper_sigma, b"el", False, greek_final),
        (FLOW, b"greekFinalSigmaMiddle"): lambda: case_tag(greek_middle_in, b"el", False, greek_middle_out),
        (FLOW, b"greekSigmaAlone"): lambda: case_tag(greek_sigma, b"el", False, greek_lower_sigma),
        (FLOW, b"greekDoubleSigma"): lambda: case_tag(greek_double_in, b"el", False, greek_double_out),
        (FLOW, b"greekSigmaPunct"): lambda: case_tag(greek_punct_in, b"el", False, greek_punct_out),
        (FLOW, b"greekUpper"): lambda: case_tag(greek_upper_in, b"el", True, greek_upper_out),
        (FLOW, b"lithuanianLowerIDot"): lambda: case_tag(lith_i_in, b"lt", False, lith_i_out),
        (FLOW, b"lithuanianLowerJDot"): lambda: case_tag(lith_j_in, b"lt", False, lith_j_out),
        (FLOW, b"lithuanianLowerIgrave"): lambda: case_tag(lith_igrave_in, b"lt", False, lith_igrave_out),
        (FLOW, b"lithuanianLowerPlain"): lambda: case_tag(b"I", b"lt", False, b"i"),
        (FLOW, b"rootLowerI"): lambda: case_static(b"I", b"ROOT", False, b"i"),
        (FLOW, b"usUpperSharp"): lambda: case_static(strasse_lower, b"US", True, b"STRASSE"),
        (FLOW, b"englishLower"): lambda: case_static(b"Hello", b"ENGLISH", False, b"hello"),
        (FLOW, b"localeTagParsing"): units_locale_tag_parsing,
        (FLOW, b"localeConstructorRegion"): units_locale_ctor_region,
        (FLOW, b"localeConstructorLanguage"): units_locale_ctor_language,
        (FLOW, b"localeDefault"): units_locale_default,
        (FLOW, b"localeEquals"): units_locale_equals,
        (FLOW, b"localeRootNotEqual"): units_locale_root_not_equal,
        (FLOW, b"localeEmptyTag"): units_locale_empty_tag,
        (FLOW, b"localeRootLanguageEmpty"): units_locale_root_language_empty,
        (FLOW, b"localeInvalidTag"): units_locale_invalid_tag,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    field_ids_off = proto_ids_off + 12 * len(protos)
    method_ids_off = field_ids_off + 8 * len(field_defs)
    method_count = len(method_defs)
    classes = [FLOW]
    class_defs_off = method_ids_off + 8 * method_count
    data_off = class_defs_off + 32 * len(classes)

    type_list_offsets = {}
    type_list_blob = bytearray()
    for return_desc, params in protos:
        if not params:
            continue
        type_list_offsets[(return_desc, params)] = data_off + len(type_list_blob)
        type_list_blob += struct.pack("<I", len(params))
        for param in params:
            type_list_blob += struct.pack("<H", T[param])
        type_list_blob += b"\x00" * ((-len(type_list_blob)) % 4)
    string_data_off = data_off + len(type_list_blob)

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        utf16_len = sum(1 for byte in text if (byte & 0xC0) != 0x80)
        strings_blob += uleb(utf16_len) + text + b"\x00"
    code_base = dexfix.align4(string_data_off + len(strings_blob))

    code_items = {}
    code_offsets = {}
    cursor = code_base
    for method_idx, (cls, name, _proto) in enumerate(method_defs):
        if (cls, name) not in builders:
            continue
        units, regs, ins, outs, tries = builders[(cls, name)]()
        item = code_item(units, regs, ins, outs, tries)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in classes])
    for _class_idx, cls in class_indexes:
        direct = []
        virtual = []
        for method_idx, (mcls, name, _proto) in enumerate(method_defs):
            if mcls != cls:
                continue
            if name == b"<init>" or cls == FLOW:
                direct.append(method_idx)
            else:
                virtual.append(method_idx)
        data = bytearray([0, 0, len(direct), len(virtual)])
        for members in (direct, virtual):
            previous = 0
            for method_idx in members:
                flags = 0x0009 if cls == FLOW and method_defs[method_idx][1] != b"<init>" else 0x0001
                data += uleb(method_idx - previous)
                data += uleb(flags)
                data += uleb(code_offsets[method_idx])
                previous = method_idx
        class_datas[cls] = bytes(data)
        class_data_offsets[cls] = cursor
        cursor += dexfix.align4(len(data))

    map_off = dexfix.align4(cursor)
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0004, len(field_defs), field_ids_off),
        (0x0005, method_count, method_ids_off),
        (0x0006, len(classes), class_defs_off),
    ]
    if type_list_blob:
        map_items.append((0x1001, 1, data_off))
    map_items += [
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, len(classes), class_data_offsets[class_indexes[0][1]]),
        (0x1000, 1, map_off),
    ]
    assert map_items == sorted(map_items, key=lambda item: item[2])
    file_size = map_off + 4 + 12 * len(map_items)

    header = bytearray(header_size)
    header[0:8] = b"dex\n035\x00"
    struct.pack_into("<I", header, 32, file_size)
    struct.pack_into("<I", header, 36, header_size)
    struct.pack_into("<I", header, 40, 0x12345678)
    struct.pack_into("<I", header, 52, map_off)
    struct.pack_into("<I", header, 56, len(strings))
    struct.pack_into("<I", header, 60, string_ids_off)
    struct.pack_into("<I", header, 64, len(TYPES))
    struct.pack_into("<I", header, 68, type_ids_off)
    struct.pack_into("<I", header, 72, len(protos))
    struct.pack_into("<I", header, 76, proto_ids_off)
    struct.pack_into("<I", header, 80, len(field_defs))
    struct.pack_into("<I", header, 84, field_ids_off)
    struct.pack_into("<I", header, 88, method_count)
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, len(classes))
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - data_off)
    struct.pack_into("<I", header, 108, data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for return_desc, params in protos:
        def shorty_char(desc):
            if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
                return desc
            if desc.startswith(b"L") or desc.startswith(b"["):
                return b"L"
            return desc[0:1]

        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    field_ids = b"".join(
        struct.pack("<HHI", T[cls], T[type_desc], S[name])
        for cls, name, type_desc in field_defs
    )
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    super_of = {FLOW: OBJECT}
    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            0x1,
            T[super_of[cls]],
            0,
            S[SOURCE],
            0,
            class_data_offsets[cls],
            0,
        )

    body = bytearray()
    body += (
        header
        + string_ids
        + type_ids
        + protos_blob
        + field_ids
        + methods_blob
        + class_defs_blob
    )
    assert len(body) == data_off
    body += type_list_blob
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in sorted(code_items):
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    for _class_idx, cls in class_indexes:
        assert len(body) == class_data_offsets[cls]
        body += class_datas[cls]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    body += b"\x00" * (map_off - len(body))
    body += struct.pack("<I", len(map_items))
    for item_type, size, off in map_items:
        assert off % 4 == 0, (item_type, off)
        body += struct.pack("<HHII", item_type, 0, size, off)
    assert len(body) == file_size, (len(body), file_size)

    dexfix.write_integrity(body)
    return bytes(body)


def main() -> int:
    data = build_dex()
    digest = hashlib.sha256(data).hexdigest()
    if EXPECTED_SHA256 == "PLACEHOLDER":
        print(f"dex {len(data)} {digest}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_strlocale.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
