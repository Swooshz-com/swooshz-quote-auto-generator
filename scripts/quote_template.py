#!/usr/bin/env python3
"""Read and check admin-built quote template definitions (sqag.quote-template.v1).

A quote template says where each part of a quotation sits on the Excel grid and how
it looks. This module only reads and checks a definition; it never renders one.
The reader is default-deny: unknown keys, wrong types, out-of-range numbers,
invisible or control characters and missing required blocks are all refused with a
QuoteTemplateError that names the offending path. Standard library only.

The full contract is in docs/quote-template-schema.md.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

SCHEMA_ID = "sqag.quote-template.v1"
MAX_DEFINITION_BYTES = 64 * 1024
MAX_BLOCKS = 30
MAX_FREE_TEXT_BLOCKS = 10
# One quote details block per field it can show (QUOTE_FIELDS other than blank).
MAX_QUOTE_DETAILS_BLOCKS = 3
MAX_TABLE_COLUMNS = 8
MIN_GRID_COLUMNS = 4
MAX_GRID_COLUMNS = 12
# Longest number text accepted in definition JSON; every real value is far shorter.
MAX_NUMBER_CHARACTERS = 32
A4_MM = (210.0, 297.0)
POINTS_PER_MM = 72 / 25.4
# A grid width unit is the widest digit of the sheet's Normal font, which the renderer sets to the theme
# font and size. Widest digit advance (0-9) of each allowed font as a fraction of the em, from the font
# files; Carlito and Liberation Sans, which LibreOffice prints with, have the same widths.
DIGIT_EM = {"Calibri": 1038 / 2048, "Arial": 1139 / 2048}
# Advances of those fonts' letters from the space to "~", regular and bold, in 2048ths of the em, from the same font files:
# they tell which line of the top section, and which table heading, is wider than the room it has.
FONT_UNITS_PER_EM = 2048
TEXT_WIDTHS = {
    "Calibri": ((
        463, 667, 821, 1020, 1038, 1464, 1397, 452, 621, 621, 1020, 1020, 511, 627, 517, 791, 1038, 1038, 1038, 1038,
        1038, 1038, 1038, 1038, 1038, 1038, 548, 548, 1020, 1020, 1020, 949, 1831, 1185, 1114, 1092, 1260, 1000, 941,
        1292, 1276, 516, 653, 1064, 861, 1751, 1322, 1356, 1058, 1378, 1112, 941, 998, 1314, 1162, 1822, 1063, 998, 959,
        628, 791, 628, 1020, 1020, 596, 981, 1076, 866, 1076, 1019, 625, 964, 1076, 470, 490, 931, 470, 1636, 1076,
        1080, 1076, 1076, 714, 801, 686, 1076, 925, 1464, 887, 927, 809, 644, 943, 644, 1020,
    ), (
        463, 667, 898, 1020, 1038, 1493, 1443, 478, 638, 638, 1020, 1020, 528, 627, 547, 880, 1038, 1038, 1038, 1038,
        1038, 1038, 1038, 1038, 1038, 1038, 565, 565, 1020, 1020, 1020, 949, 1840, 1241, 1148, 1084, 1291, 999, 940,
        1305, 1292, 546, 678, 1120, 866, 1790, 1349, 1385, 1090, 1405, 1153, 968, 1014, 1337, 1211, 1856, 1128, 1064,
        979, 665, 880, 665, 1020, 1020, 615, 1011, 1099, 857, 1099, 1031, 648, 971, 1099, 503, 523, 983, 503, 1666,
        1099, 1101, 1099, 1099, 728, 817, 710, 1099, 969, 1526, 941, 970, 814, 704, 973, 704, 1020,
    )),
    "Arial": ((
        569, 569, 727, 1139, 1139, 1821, 1366, 391, 682, 682, 797, 1196, 569, 682, 569, 569, 1139, 1139, 1139, 1139,
        1139, 1139, 1139, 1139, 1139, 1139, 569, 569, 1196, 1196, 1196, 1139, 2079, 1366, 1366, 1479, 1479, 1366, 1251,
        1593, 1479, 569, 1024, 1366, 1139, 1706, 1479, 1593, 1366, 1593, 1479, 1366, 1251, 1479, 1366, 1933, 1366, 1366,
        1251, 569, 569, 569, 961, 1139, 682, 1139, 1139, 1024, 1139, 1139, 569, 1139, 1139, 455, 455, 1024, 455, 1706,
        1139, 1139, 1139, 1139, 682, 1024, 569, 1139, 1024, 1479, 1024, 1024, 1024, 684, 532, 684, 1196,
    ), (
        569, 682, 971, 1139, 1139, 1821, 1479, 487, 682, 682, 797, 1196, 569, 682, 569, 569, 1139, 1139, 1139, 1139,
        1139, 1139, 1139, 1139, 1139, 1139, 682, 682, 1196, 1196, 1196, 1251, 1997, 1479, 1479, 1479, 1479, 1366, 1251,
        1593, 1479, 569, 1139, 1479, 1251, 1706, 1479, 1593, 1366, 1593, 1479, 1366, 1251, 1479, 1366, 1933, 1366, 1366,
        1251, 682, 569, 682, 1196, 1139, 682, 1139, 1251, 1139, 1251, 1139, 682, 1251, 1251, 569, 569, 1139, 569, 1821,
        1251, 1251, 1251, 1251, 797, 1139, 682, 1251, 1139, 1593, 1139, 1139, 1024, 797, 573, 797, 1196,
    )),
}
# The same for other letters and signs of those fonts, from the font files: signs, Latin letters that are no accented form of a
# plain one, Greek, Cyrillic, Hebrew and Arabic (each letter as it stands alone, its widest form). Runs of letters from the
# first one's code, three hex digits a letter; 000 is a letter the font lacks or a mark over a letter.
MORE_TEXT_WIDTHS = {
    "Calibri": ({
        0x00A1: (
            "29b3fc40e3fc40e3fc3fc3246ad3384193fc27340e3272b63fc2b02ad2564664b02052751f836141951755f5673b54a14a14a14a1"
            "4a14a161b4443e83e83e83e82042042042044ff52a54c54c54c54c54c3fc54f5225225225223e64224383d53d53d53d53d53d562f"
            "3623fb3fb3fb3fb1d61d61d61d64344344384384384384383fc43c43443443443439f43439f"
        ),
        0x0110: "4ff46a",
        0x0131: "1d6",
        0x0141: "3701fb",
        0x0152: "6ef6cc",
        0x0391: (
            "4a145a3534843e83bf4fc54c2044284956d752a3ef54c4fc4220003ab3e63e66134276005502043e648a3a544c23245548a440392"
            "4303a52c844c4412323a33b446639730243846c4123494413194555363695a9592"
        ),
        0x0400: (
            "3e83e84ff3704613ad20420428d6fa7034f24585224384f54a144d45a3705273e86683ca5225224584e36d74fc54c4f94224443e6"
            "43859442751c4726f271e4eb6184404627084713d54433d52c44773fb5833624534533b641556944743842a43436231939f4fe377"
            "4553c05d45fe44a5543c238b5c63cb3fb3fb4532c438d3211d61d61ea6026284433b645339f433"
        ),
        0x0490: "3762d5",
        0x05D0: "44b3f32f338f48f1da25349d46e1da3903ce3784ae4a51da2eb48b43142745437a3e244b39058c4d7",
        0x060C: "266",
        0x061B: "266",
        0x061F: "3ca",
        0x0621: (
            "30127617937a18555b1856692c66696694ca4ca4ca34734735835872b72b84684661c61c4b54b572072055b55b55b05f6c84f9556"
            "45f36e45b52437a55b55b"
        ),
        0x0660: "410410410410410410410410410410",
        0x2010: "27300040e3fc73e73e3293fc1ff1ff1ff1ff3593593593583fc3fc3fc000205000586",
        0x2032: "1c4334",
        0x2039: "2b62b6",
        0x20AC: "40e",
        0x2122: "5a4",
        0x2212: "3fc",
        0x2248: "3fc",
        0x2260: "3fc",
        0x2264: "3fc3fc",
    }, {
        0x00A1: (
            "29b3fc40e3fc40e3fc3fc3516ad35444f3fc27340e31f2bd3fc2b42b02684824c822426d20537b44f54358759d3b54d94d94d94d9"
            "4d94d963443c3e73e73e73e722222222222251d5455695695695695693fc5725395395395394284424703f33f33f33f33f33f3633"
            "3594074074074071f71f71f71f744b44b44d44d44d44d44d3fc45a44b44b44b44b3ca44b3ca"
        ),
        0x0110: "51d48d",
        0x0131: "1f7",
        0x0141: "37621c",
        0x0152: "6fe6be",
        0x0391: (
            "4d947c34749f3e73d350c5692224604c06fe5453f056950c4420003c23f64286694686765722224284ba3a945a24a4634ba45d3bd"
            "4433a92ea45a45c24a3d73e44823c531544d4a243e34145b32446359839b5e75be"
        ),
        0x0400: (
            "3e73e751637544f3c82222222a672a72c50f4815374615074d947247c3755623e76a93db5375374815086fe50c56950a44243c3f6"
            "4615ca46854348e72d76a51d66346d44f74f4983f34423f52d64a84075e536a4744743f54355b545d44d44644b35931e3ca5673ad"
            "47f3e861b6504775b23f537f6063fc40740746d2d63803311f71f720b63665a4613f54743ca44c"
        ),
        0x0490: "3792f0",
        0x05D0: "4653fb30839c4991ff2794ab4881ff3923cf3804bb4b81ff2fc4b044f4404673b240a47a3925c84e9",
        0x060C: "283",
        0x061B: "283",
        0x061F: "3ca",
        0x0621: (
            "30c27a18a39b18255d1826842e16846844f04f04f037f37f3723727727728788786526524cd4cd75d75d55d55d55d06a6fe5165a3"
            "47e3a047456439b55d55d"
        ),
        0x0660: "410410410410410410410410410410",
        0x2010: "27300040e3fc73e73e3d93fe21021021021037b37b37b37b3fc3fc3fc0002230005b1",
        0x2032: "1b7343",
        0x2039: "2c12c1",
        0x20AC: "40e",
        0x2122: "5c3",
        0x2212: "3fc",
        0x2248: "3fc",
        0x2260: "3fc",
        0x2264: "3fc3fc",
    }),
    "Arial": ({
        0x00A1: (
            "2aa4734734734732144732aa5e52f64734ac2aa5e546b3334642aa2aa2aa49c44c2aa2aa2aa2ec4736ac6ac6ac4e3556556556556"
            "5565568005c75565565565562392392392395c75c76396396396396394ac6395c75c75c75c75565564e347347347347347347371d"
            "4004734734734732392392392394734734734734734734734644e3473473473473400473400"
        ),
        0x0110: "5c7473",
        0x0131: "239",
        0x0141: "4731c7",
        0x0152: "80078d",
        0x0391: (
            "5565564685585564e35c76392395565586aa5c75336395c75560004f24e35566625566af5fb2395564a03914731c74604a049a400"
            "4743913874734731c740040049c40039547358548d3db4f03294605304335b463f"
        ),
        0x0400: (
            "5565576eb4555c05562392394008758156d54a95c05155c055654055645556b5567634d55c05c04a95406aa5c76395c05565c74e3"
            "5156155565eb5557557806557155405c08155c74734954402eb4ab47355a3ab4784783804ab58046b4734554734003aa400695400"
            "49542b66b6955005c042b4156004554734734732eb4154001c72391c774068047338047840046b"
        ),
        0x0490: "3e934a",
        0x05D0: "4814563314114d11f930f4ca4b81f94133b03b44ca4cf1f92d249843c48845f3b13d446641358e524",
        0x060C: "28d",
        0x061B: "28d",
        0x061F: "2da",
        0x0621: (
            "34d1a81a83751a851b1a85b52425b55b54814814812b32b33e93e96926928c98c94a74a745a45a67f67f51b51b51b1a864f4a74cf"
            "40d2b443524237551b51b"
        ),
        0x0660: "435435435435435435435435435435",
        0x2010: "00000047347380080034e46b1c71c71c71c72aa2aa2aa2aa4734732cd000000000800",
        0x2032: "1802d5",
        0x2039: "2aa2aa",
        0x20AC: "473",
        0x2122: "800",
        0x2212: "4ac",
        0x2248: "464",
        0x2260: "464",
        0x2264: "464464",
    }, {
        0x00A1: (
            "2aa47347347347323d4732aa5e52f64734ac2aa5e546b3334642aa2aa2aa49c4732aa2aa2aa2ec4736ac6ac6ac4e35c75c75c75c7"
            "5c75c78005c75565565565562392392392395c75c76396396396396394ac6395c75c75c75c75565564e347347347347347347371d"
            "4734734734734732392392392394e34e34e34e34e34e34e34644e34e34e34e34e34734e3473"
        ),
        0x0110: "5c74e3",
        0x0131: "239",
        0x0141: "4e3239",
        0x0152: "80078d",
        0x0391: (
            "5c75c74cf5c05564e35c76392395c75566aa5c75266395c75560004cd4e355669155667966a2395564eb39c4e32394a84eb4e2473"
            "4da3cc3af4e34532394764734e54733904e36204f34295793924a85b949b6076c2"
        ),
        0x0400: (
            "55655a7154895b15562392354738c08807004e25c04fa5c05c75c05c74895b355673b5035c05c04e259d6aa5c76395c05565c74e3"
            "4fa6d45565d859f80a8276f57d55c05b18405c04734f14eb3555144735ac3fa4eb4eb4015155eb4d54e34d54e34733eb473700473"
            "4eb4a56ab6c05d56d54eb46b6d54ab4734734e335546b4732392402397c07404e34014eb4734d5"
        ),
        0x0490: "3e5393",
        0x05D0: "4a949b3a74664ea22f34e4ed50322f42c3ed3f84e350a22f3164e84594c04b23ff41849542c5b8563",
        0x060C: "28d",
        0x061B: "28d",
        0x061F: "2da",
        0x0621: (
            "3c01e81bc39c1bc5281bc5322be53253249e49e49e2be2be37637673273288088043043045445460e60e5285285281966104e6454"
            "39c2e24542be39c528528"
        ),
        0x0660: "47e47e47e47e47e47e47e47e47e47e",
        0x2010: "0000004734738008003fb46b2392392392394004004004004734732cd000000000800",
        0x2032: "1eb3d5",
        0x2039: "2aa2aa",
        0x20AC: "473",
        0x2122: "800",
        0x2212: "4ac",
        0x2248: "464",
        0x2260: "464",
        0x2264: "464464",
    }),
}
# Neither font has Thai, Devanagari or Tamil letters. Excel prints them from Tahoma and Nirmala UI, whichever of the two fonts
# the cell asks for: regular, then bold.
BORROWED_TEXT_WIDTHS = ({
    0x0E01: (
        "4c34e753d4ec4ec5623f04734f65045816e56a84f84f84736796fa6d34ec4ec4ae5ba4524e550a50a50e50e5aa5964f84cb4a236f"
        "4894ee4f83e14ec5f44dd55c5b84c34c343b3960003e13e10000000000000000000000000000000004b62a84bc3f03894173e13fe"
        "0000000000000000000000004d14d150e57b5815dd5dd52b6316315b858d885"
    ),
    0x0903: (
        "0016906908a44884885a37a37496014904904904908a48a48a48a46e86c44fd5236c05696545fd6206534ba56f5b95215ee4e5519"
        "4fb5124dc4dc4d17284fc5bc5634fa3e93e95b770b70b4b46424da5c34d10002140004b8214214214000000000000000000000000"
        "21421421421400021e2148870000000000000000000006e86c44fd5fd5b95217285047496010000003755124263b04614324b44e2"
        "4e75404a3487"
    ),
    0x0B83: (
        "60100092fa9786c6968f4bec0000000006da6da788000770770fff71500000000088167800079a00093e6cf000000000d7f6f2000"
        "00000066da0b6ce0000000007ad8305aa7358048a27a583f9dbadca94cfe0000000000005ad21600000100100000000071d5d69c6"
        "000fffffffff00000000078a0000000000000000008a20000000000000000000000000000000000000000004777158e082f7e6927"
        "9186da98e93e"
    ),
}, {
    0x0E01: (
        "5715985be5805805db45a4f05605f462b7937a85935934d56be80e8395805805715d34c756f5735735d75d766866859355e552433"
        "57152559343f5815aa5255ae6935105104813cf00043f43f00000000000000000000000000000000057d2be50c3d93d943143f458"
        "0000000000000000000000004f250e5ba6375a863d63d5737ba6316cb63d85a"
    ),
    0x0903: (
        "0016d96d994f4e24e25b07cd76a6a44c94c950250294f94f94f94f73f7ad5705737085a96c96746c66e85125db5ef51068c53b5af"
        "5125b758a58a51a7765446635bd5564414416207957955176ca542662511000276000503276276276000000000000000000000000"
        "27627627627600028027696400000000000000000000073f7ad5706745e551077655175f67c0000003d95cb48a3ff4ba45b52c4e6"
        "52b5c34f94d9"
    ),
    0x0B83: (
        "63c0009ddb3f8e36fc91fc390000000007137137e4000822822fff7540000000008e96b60007e20009d06c8000000000e7c742000"
        "000000704abb75e0000000007fe8876127ac8a392e7ea8f7a43b71b84dac00000000000061c266000001001000000000799619a13"
        "000fffffffff00000000081e00000000000000000092e0000000000000000000000000000000000000000004c175493f88d885959"
        "9637139db9a2"
    ),
})


def _letter_widths(font: str, bold: int) -> dict[str, int]:
    runs = {ord(" "): TEXT_WIDTHS[font][bold]}
    for start, packed in (*MORE_TEXT_WIDTHS[font][bold].items(), *BORROWED_TEXT_WIDTHS[bold].items()):
        runs[start] = tuple(int(packed[at:at + 3], 16) for at in range(0, len(packed), 3))
    return {chr(start + index): width for start, widths in runs.items() for index, width in enumerate(widths) if width}


LETTER_WIDTHS = {font: tuple(_letter_widths(font, bold) for bold in (0, 1)) for font in TEXT_WIDTHS}
# Page fit is a model with a measured margin, not an exact copy of Excel. Excel for Windows sizes the
# digit from the font hinted at a whole-pixel size on its display, so the unit below is the narrowest of
# the exact width and its whole-pixel width at each Windows scaling preset. Excel prints rows taller than
# their set height, in proportion to it and by up to 4.8 % depending on the theme font (measured at
# 192 dpi, printing to Microsoft Print to PDF). Each row is counted 0.75 pt taller and a page keeps one
# row spare: at 100 % print scale that allows rows at least 6.4 % taller than set at every allowed row
# height and margin. Below 100 % one spare row is a smaller share of the page (2.5 % at the 13 % floor);
# there Excel's print zoom comes out below the modelled scale, which left 1 to 18 rows to spare in every
# layout measured at 192 dpi. This rule's margin was measured at 192 dpi only; 96 dpi was measured under
# the earlier rule, on 15 to 20 pt rows. Excel cannot print below 10 %; its digit can be a fifth wider
# than the unit, so the reader refuses a sheet that would need less than 13 %.
DISPLAY_DPIS = (96, 120, 144, 168, 192, 216, 240, 288, 336)
PRINTED_ROW_ALLOWANCE_POINTS = 0.75
SPARE_ROWS_PER_PAGE = 1
MIN_PRINT_SCALE = 0.13
# Excel's hinted digit is at least 0.926 times the unit over both fonts, every half-point size from 7 to
# 20 and every Windows scaling preset (486 cases read from GDI), so pictures and text boxes are placed
# in whole 96-dpi pixels of 0.92 units, never wider than Excel draws the column. That holds only at
# half-point sizes (Excel's own font-size steps): between them the hinted digit can be narrower (0.907
# of the unit at Calibri 11.6 at 96 dpi), so the reader accepts font sizes in half-point steps only.
MIN_HINTED_DIGIT_RATIO = 0.92
FONT_SIZE_STEP_PT = 0.5
# Excel draws each character of a number in whole pixels of its display, so a number can be drawn wider than its letters'
# own widths: by at most 0.461 points a character over 8 to 20 points, both fonts, nine display scalings, numbers and the
# dates of all twelve months (widths read from Windows). Under 8 points Excel's own cells need more than those widths: up to
# 1.24 points a character, measured in bold Calibri 7.5. In small type that is enough to show ### where the widths fit.
DRAWN_CHARACTER_ALLOWANCE_PT = 0.47
SMALL_TYPE_PT = 8
SMALL_TYPE_DRAWN_CHARACTER_ALLOWANCE_PT = 1.25
# A quantity column must hold this many digits at the item table's font size; a longer quantity on a
# quote is refused when the quote is made. Digit advance as a fraction of the font size.
MIN_QUANTITY_DIGITS = 3
QUANTITY_DIGIT_EM = 0.55
# Points of a cell's width that its text cannot use (the cell's own padding).
CELL_TEXT_PADDING_POINTS = 6
EMU_PER_MM = 36_000
EMU_PER_POINT = 12_700
EMU_PER_PIXEL = 9525
# The fewest rows a page may leave for items after its header, and the narrowest description in
# width units (about 27 characters a line), so an ordinary item still fits and wraps sensibly.
MIN_BODY_ROWS = 20
MIN_DESCRIPTION_WIDTH_UNITS = 30
STANDARD_TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "templates" / "quote-template" / "standard.json"

# Fonts installed in the deploy image and checked by CI before PDF rendering
# (Calibri renders as Carlito, Arial as Liberation Sans).
ALLOWED_FONTS = ("Calibri", "Arial")
ALIGNMENTS = ("left", "center", "right")
VERTICAL_ALIGNMENTS = ("top", "middle", "bottom")
HEADER_ONLY_TYPES = ("logo", "company_details", "client_details", "quote_details")
BODY_ONLY_TYPES = ("item_table", "totals", "terms", "notes", "signature", "acceptance")
BLOCK_TYPES = HEADER_ONLY_TYPES + BODY_ONLY_TYPES + ("free_text",)
TABLE_COLUMN_KEYS = ("position", "quantity", "unit", "description", "unit_price", "amount")
COMPANY_FIELDS = ("header_lines", "project_number", "blank")
CLIENT_FIELDS = ("client_name", "client_address", "attention", "client_title", "blank")
QUOTE_FIELDS = ("quote_date", "project_title", "project_number", "blank")
HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
# Characters that hide, reorder or break text: every control, format, surrogate,
# private-use and unassigned code point, plus line and paragraph separators.
REFUSED_CHARACTER_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def drawn_character_allowance(size_pt: float) -> float:
    """Points Excel may draw each character of a number wider than its letter, in type of this size."""
    return SMALL_TYPE_DRAWN_CHARACTER_ALLOWANCE_PT if size_pt < SMALL_TYPE_PT else DRAWN_CHARACTER_ALLOWANCE_PT


class QuoteTemplateError(ValueError):
    """A quote template definition was refused. `path` names where."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def _refuse(path: str, message: str) -> None:
    raise QuoteTemplateError(path, message)


def _object(value: Any, path: str, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(value, dict):
        _refuse(path, "must be an object")
    unknown = sorted((key for key in value if key not in required and key not in optional), key=str)
    if unknown:
        _refuse(f"{path}.{unknown[0]}", "is not a known key")
    missing = [key for key in required if key not in value]
    if missing:
        _refuse(f"{path}.{missing[0]}", "is required")
    return value


def _integer(value: Any, path: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _refuse(path, "must be a whole number")
    if not low <= value <= high:
        _refuse(path, f"must be between {low} and {high}")
    return value


def _number(value: Any, path: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _refuse(path, "must be a number")
    in_range = low <= value <= high if isinstance(value, int) else math.isfinite(value) and low <= value <= high
    if not in_range:
        _refuse(path, f"must be between {low:g} and {high:g}")
    return float(value)


def _font_size(value: Any, path: str) -> float:
    """A font size from 7 to 20 points in half-point steps (see FONT_SIZE_STEP_PT)."""
    size = _number(value, path, 7, 20)
    if size / FONT_SIZE_STEP_PT != round(size / FONT_SIZE_STEP_PT):
        _refuse(path, "must be a whole or half point size, such as 11 or 11.5")
    return size


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        _refuse(path, "must be true or false")
    return value


def _choice(value: Any, path: str, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in choices:
        _refuse(path, "must be one of: " + ", ".join(choices))
    return value


def _text(value: Any, path: str, max_length: int, *, allow_empty: bool = True) -> str:
    """Return checked display text as entered (trimmed, NFC).

    Text starting with = + - or @ stays as typed: the generator writes every template text as an
    inline string, which Excel never runs as a formula, so no apostrophe is needed (and it would show).
    """
    if not isinstance(value, str):
        _refuse(path, "must be text")
    for character in value:
        if unicodedata.category(character) in REFUSED_CHARACTER_CATEGORIES:
            _refuse(path, f"contains a hidden or control character (U+{ord(character):04X})")
    text = unicodedata.normalize("NFC", value).strip()
    if not text and not allow_empty:
        _refuse(path, "must not be empty")
    if len(text) > max_length:
        _refuse(path, f"must be at most {max_length} characters")
    return text


def _color(value: Any, path: str) -> str:
    if not isinstance(value, str) or not HEX_COLOR.fullmatch(value):
        _refuse(path, "must be a colour like #1A2B3C")
    return value.upper()


def _list(value: Any, path: str, low: int, high: int) -> list[Any]:
    if not isinstance(value, list):
        _refuse(path, "must be a list")
    if not low <= len(value) <= high:
        _refuse(path, f"must have between {low} and {high} entries")
    return value


def _fields(value: Any, path: str, allowed: tuple[str, ...]) -> list[str]:
    items = _list(value, path, 1, 8)
    result = []
    for index, item in enumerate(items):
        field = _choice(item, f"{path}[{index}]", allowed)
        if field != "blank" and field in result:
            _refuse(f"{path}[{index}]", "is listed twice")
        result.append(field)
    if all(field == "blank" for field in result):
        _refuse(path, "must name at least one field other than blank")
    return result


def _read_page(value: Any) -> dict[str, Any]:
    page = _object(
        value, "page",
        ("size", "orientation", "margins_mm", "row_height_pt", "first_page_rows", "page_rows"),
        ("continuation_top_rows",),
    )
    margins = _object(page["margins_mm"], "page.margins_mm", ("left", "right", "top", "bottom", "header", "footer"))
    result = {
        "size": _choice(page["size"], "page.size", ("A4",)),
        "orientation": _choice(page["orientation"], "page.orientation", ("portrait", "landscape")),
        "margins_mm": {
            key: _number(margins[key], f"page.margins_mm.{key}", *((0, 20) if key in {"header", "footer"} else (5, 40)))
            for key in ("left", "right", "top", "bottom", "header", "footer")
        },
        "row_height_pt": _number(page["row_height_pt"], "page.row_height_pt", 12, 40),
        "first_page_rows": _integer(page["first_page_rows"], "page.first_page_rows", 20, 150),
        "page_rows": _integer(page["page_rows"], "page.page_rows", 20, 150),
        "continuation_top_rows": _integer(page.get("continuation_top_rows", 2), "page.continuation_top_rows", 0, 10),
    }
    for key in ("header", "footer"):
        side = "top" if key == "header" else "bottom"
        if result["margins_mm"][key] > result["margins_mm"][side]:
            _refuse(f"page.margins_mm.{key}", f"must not be larger than the {side} margin")
    return result


def _read_grid(value: Any) -> dict[str, Any]:
    grid = _object(value, "grid", ("columns",))
    columns = []
    for index, column in enumerate(_list(grid["columns"], "grid.columns", MIN_GRID_COLUMNS, MAX_GRID_COLUMNS)):
        path = f"grid.columns[{index}]"
        column = _object(column, path, ("width",), ("hidden",))
        columns.append({
            "width": _number(column["width"], f"{path}.width", 4, 60),
            "hidden": _boolean(column.get("hidden", False), f"{path}.hidden"),
        })
    if all(column["hidden"] for column in columns):
        _refuse("grid.columns", "must keep at least one column visible")
    return {"columns": columns}


def _read_theme(value: Any) -> dict[str, Any]:
    theme = _object(value, "theme", ("font", "size_pt", "color", "heading_color"))
    return {
        "font": _choice(theme["font"], "theme.font", ALLOWED_FONTS),
        "size_pt": _font_size(theme["size_pt"], "theme.size_pt"),
        "color": _color(theme["color"], "theme.color"),
        "heading_color": _color(theme["heading_color"], "theme.heading_color"),
    }


def _read_labels(value: Any) -> dict[str, str]:
    labels = _object(value, "labels", ("total", "attention", "project_number"))
    return {
        "total": _text(labels["total"], "labels.total", 40, allow_empty=False),
        "attention": _text(labels["attention"], "labels.attention", 40),
        "project_number": _text(labels["project_number"], "labels.project_number", 40),
    }


def _read_style(value: Any, path: str) -> dict[str, Any]:
    style = _object(value, path, (), ("font", "size_pt", "bold", "italic", "color", "align"))
    result: dict[str, Any] = {}
    if "font" in style:
        result["font"] = _choice(style["font"], f"{path}.font", ALLOWED_FONTS)
    if "size_pt" in style:
        result["size_pt"] = _font_size(style["size_pt"], f"{path}.size_pt")
    for key in ("bold", "italic"):
        if key in style:
            result[key] = _boolean(style[key], f"{path}.{key}")
    if "color" in style:
        result["color"] = _color(style["color"], f"{path}.color")
    if "align" in style:
        result["align"] = _choice(style["align"], f"{path}.align", ALIGNMENTS)
    return result


TYPE_KEYS: dict[str, tuple[str, ...]] = {
    "logo": ("logo",),
    "company_details": ("fields",),
    "client_details": ("fields", "address_rows", "indent_cols"),
    "quote_details": ("fields",),
    "item_table": ("columns", "currency_row"),
    "totals": ("label_col", "currency_col"),
    "terms": (),
    "notes": (),
    "signature": ("line_chars",),
    "acceptance": ("line_chars",),
    "free_text": ("heading", "lines"),
}


def _read_block(value: Any, index: int, grid_columns: int, header_rows: int) -> dict[str, Any]:
    path = f"blocks[{index}]"
    if not isinstance(value, dict):
        _refuse(path, "must be an object")
    block_type = _choice(value.get("type"), f"{path}.type", BLOCK_TYPES)
    area = _choice(value.get("area"), f"{path}.area", ("header", "body"))
    if block_type in HEADER_ONLY_TYPES and area != "header":
        _refuse(f"{path}.area", f"a {block_type} block belongs in the header")
    if block_type in BODY_ONLY_TYPES and area != "body":
        _refuse(f"{path}.area", f"a {block_type} block belongs in the body")
    place = ("row", "rows") if area == "header" else ()
    body_optional = ("beside", "gap_before") if area == "body" else ()
    box_optional = ("box",) if block_type == "company_details" else ()
    _object(value, path, ("type", "area", "col", "span") + place + TYPE_KEYS[block_type], ("style",) + body_optional + box_optional)

    col = _integer(value["col"], f"{path}.col", 1, grid_columns)
    span = _integer(value["span"], f"{path}.span", 1, grid_columns)
    if col + span - 1 > grid_columns:
        _refuse(f"{path}.span", f"runs past the last grid column ({grid_columns})")
    block: dict[str, Any] = {"type": block_type, "area": area, "col": col, "span": span}
    if area == "header":
        block["row"] = _integer(value["row"], f"{path}.row", 1, header_rows)
        block["rows"] = _integer(value["rows"], f"{path}.rows", 1, header_rows)
        if block["row"] + block["rows"] - 1 > header_rows:
            _refuse(f"{path}.rows", f"runs past the last header row ({header_rows})")
    else:
        block["beside"] = _boolean(value.get("beside", False), f"{path}.beside")
        block["gap_before"] = _integer(value.get("gap_before", 1), f"{path}.gap_before", 0, 10)
    block["style"] = _read_style(value.get("style", {}), f"{path}.style")

    if block_type == "logo":
        logo = _object(value["logo"], f"{path}.logo", ("width_mm", "height_mm", "align", "valign", "keep_aspect", "repeat"))
        block["logo"] = {
            "width_mm": _number(logo["width_mm"], f"{path}.logo.width_mm", 5, 120),
            "height_mm": _number(logo["height_mm"], f"{path}.logo.height_mm", 5, 80),
            "align": _choice(logo["align"], f"{path}.logo.align", ALIGNMENTS),
            "valign": _choice(logo["valign"], f"{path}.logo.valign", VERTICAL_ALIGNMENTS),
            "keep_aspect": _boolean(logo["keep_aspect"], f"{path}.logo.keep_aspect"),
            "repeat": _boolean(logo["repeat"], f"{path}.logo.repeat"),
        }
    elif block_type == "company_details":
        block["fields"] = _fields(value["fields"], f"{path}.fields", COMPANY_FIELDS)
        block["box"] = _read_company_box(value.get("box", {}), f"{path}.box")
    elif block_type == "client_details":
        block["fields"] = _fields(value["fields"], f"{path}.fields", CLIENT_FIELDS)
        block["address_rows"] = _integer(value["address_rows"], f"{path}.address_rows", 1, 6)
        block["indent_cols"] = _integer(value["indent_cols"], f"{path}.indent_cols", 0, 3)
        if block["indent_cols"] >= span:
            _refuse(f"{path}.indent_cols", "must be smaller than the block span")
    elif block_type == "quote_details":
        block["fields"] = _fields(value["fields"], f"{path}.fields", QUOTE_FIELDS)
    elif block_type in {"signature", "acceptance"}:
        block["line_chars"] = _integer(value["line_chars"], f"{path}.line_chars", 5, 60)
    if block_type in {"client_details", "quote_details"} and _field_rows(block) > block["rows"]:
        _refuse(f"{path}.rows", f"must be at least {_field_rows(block)} to fit the fields")
    elif block_type == "item_table":
        block["currency_row"] = _boolean(value["currency_row"], f"{path}.currency_row")
        block["columns"] = _read_table_columns(value["columns"], f"{path}.columns", col, span)
    elif block_type == "totals":
        block["label_col"] = _integer(value["label_col"], f"{path}.label_col", col, col + span - 1)
        block["currency_col"] = _integer(value["currency_col"], f"{path}.currency_col", 0, col + span - 1)
        if 0 < block["currency_col"] < col:
            _refuse(f"{path}.currency_col", f"must be 0 (none) or between {col} and {col + span - 1}")
    elif block_type in {"terms", "notes"} and span < 2:
        _refuse(f"{path}.span", "must be at least 2 (number column and text)")
    elif block_type == "free_text":
        block["heading"] = _text(value["heading"], f"{path}.heading", 80)
        lines = _list(value["lines"], f"{path}.lines", 0, 20)
        block["lines"] = [_text(line, f"{path}.lines[{line_index}]", 200) for line_index, line in enumerate(lines)]
        if not block["heading"] and not any(block["lines"]):
            _refuse(path, "free text needs a heading or at least one line")
        if area == "body" and block["lines"] and span < 2:
            _refuse(f"{path}.span", "must be at least 2 when the text has lines under a heading")
        needed = bool(block["heading"]) + len(block["lines"])
        if area == "header" and needed > block["rows"]:
            _refuse(f"{path}.rows", f"must be at least {needed} to fit the heading and lines")
    return block


def _read_company_box(value: Any, path: str) -> dict[str, float]:
    """Where the company details text box starts and stops inside its cells, as offsets in mm.

    left_mm and top_mm move the box's top-left corner in from the block's top-left corner, right_mm
    stops the box that far short of the block's right edge. Missing keys mean no offset.
    """
    box = _object(value, path, (), ("left_mm", "top_mm", "right_mm"))
    return {key: _number(box.get(key, 0), f"{path}.{key}", 0, 20) for key in ("left_mm", "top_mm", "right_mm")}


def _field_rows(block: dict[str, Any]) -> int:
    """Rows a cell-based header block needs: the address takes address_rows, attention a label and a name row."""
    sizes = {"client_address": block.get("address_rows", 1), "attention": 2}
    return sum(sizes.get(field, 1) for field in block["fields"])


def _read_table_columns(value: Any, path: str, block_col: int, block_span: int) -> list[dict[str, Any]]:
    columns = []
    used: set[int] = set()
    for index, column in enumerate(_list(value, path, 2, MAX_TABLE_COLUMNS)):
        column_path = f"{path}[{index}]"
        column = _object(column, column_path, ("key", "label", "col", "span", "align"), ("item_align",))
        key = _choice(column["key"], f"{column_path}.key", TABLE_COLUMN_KEYS)
        if any(existing["key"] == key for existing in columns):
            _refuse(f"{column_path}.key", "is listed twice")
        last = block_col + block_span - 1
        col = _integer(column["col"], f"{column_path}.col", block_col, last)
        span = _integer(column["span"], f"{column_path}.span", 1, block_span)
        if col + span - 1 > last:
            _refuse(f"{column_path}.span", "runs past the item table")
        cells = set(range(col, col + span))
        if cells & used:
            _refuse(f"{column_path}.col", "overlaps another table column")
        used |= cells
        align = _choice(column["align"], f"{column_path}.align", ALIGNMENTS)
        # Item rows may align differently from the heading and section rows (item numbers are
        # centred while section numbers are left); item_align defaults to align.
        columns.append({
            "key": key,
            "label": _text(column["label"], f"{column_path}.label", 40),
            "col": col,
            "span": span,
            "align": align,
            "item_align": _choice(column.get("item_align", align), f"{column_path}.item_align", ALIGNMENTS),
        })
    keys = {column["key"] for column in columns}
    for required in ("description", "amount"):
        if required not in keys:
            _refuse(path, f"the item table needs a {required} column")
    return columns


def _visible_width_units(grid: dict[str, Any], first: int, span: int) -> float:
    """Width of the visible grid columns from column number `first` (1-based) across `span` columns."""
    return sum(column["width"] for column in grid["columns"][first - 1:first - 1 + span] if not column["hidden"])


def text_em(character: str, font: str, bold: bool) -> float:
    """Advance of a character as a fraction of its font size: its own in LETTER_WIDTHS, else that of the letter it is an
    accented form of, and none for a mark over a letter. The own one comes first because some vowels are two signs side by
    side. Any other counts as a full em, which Chinese, Japanese and Korean letters are; most others are narrower, so a line
    of them is broken too early rather than cut."""
    if unicodedata.category(character) in {"Mn", "Me"}:
        return 0.0
    letter = " " if character == "\u00a0" else unicodedata.normalize("NFD", character)[0]
    widths = LETTER_WIDTHS[font][1 if bold else 0]
    return widths.get(character, widths.get(letter, FONT_UNITS_PER_EM)) / FONT_UNITS_PER_EM


def width_unit_points(theme: dict[str, Any]) -> float:
    """Narrowest width of one grid width unit, in points, for this theme's font and size.

    LibreOffice uses the digit's exact width. Excel uses the digit hinted at a whole-pixel font size on
    its display, which this approximates by rounding the exact width to whole pixels at each scaling
    preset; the spare row in printable_rows_per_page covers where the hinted digit is narrower.
    """
    exact = DIGIT_EM[theme["font"]] * theme["size_pt"]
    whole_pixels = (math.floor(exact * dpi / 72 + 0.5) * 72 / dpi for dpi in DISPLAY_DPIS)
    return min(exact, *whole_pixels)


def print_scale(page: dict[str, Any], grid: dict[str, Any], theme: dict[str, Any]) -> float:
    """Largest scale the sheet prints at: printable width over the visible width, at most 1."""
    paper_width = A4_MM[0] if page["orientation"] == "portrait" else A4_MM[1]
    margins = page["margins_mm"]
    printable_width = (paper_width - margins["left"] - margins["right"]) * POINTS_PER_MM
    visible_width = _visible_width_units(grid, 1, len(grid["columns"])) * width_unit_points(theme)
    return min(1.0, printable_width / visible_width)


def grid_column_pixels(width: float) -> int:
    """Pixels an Arial 10 sheet gives `width` units, the placement width of the bundled layout."""
    return round(width * 7 + 5)


def _printed_column_pixels(width: float, theme: dict[str, Any]) -> int:
    """Whole 96-dpi pixels of `width` units at the narrowest digit Excel draws this theme's font with."""
    return math.floor(width * width_unit_points(theme) * MIN_HINTED_DIGIT_RATIO * 96 / 72)


def drawing_column_pixels(column: dict[str, Any], theme: dict[str, Any]) -> int:
    """Pixels a grid column counts for when pictures and text boxes are placed: 0 when hidden, else the
    smaller of the Arial 10 placement width and the theme font's printed width. Reader and renderer
    both use this, so a definition the reader accepts places its drawings inside their cells."""
    if column["hidden"]:
        return 0
    return min(grid_column_pixels(column["width"]), _printed_column_pixels(column["width"], theme))


def drawing_width_emu(grid: dict[str, Any], theme: dict[str, Any], first: int, span: int) -> int:
    """EMU width of the grid columns from column number `first` (1-based) across `span` columns."""
    columns = grid["columns"][first - 1:first - 1 + span]
    return sum(drawing_column_pixels(column, theme) for column in columns) * EMU_PER_PIXEL


def cell_text_width_points(grid: dict[str, Any], first: int, span: int) -> float:
    """Points quantity text may use across the visible grid columns from `first` across `span`: 7 whole
    96-dpi pixels a width unit, less the cell padding (the bundled layout's measure). The renderer sizes
    each quote's quantity cells with this, and the reader checks a quantity column with it."""
    columns = [column for column in grid["columns"][first - 1:first - 1 + span] if not column["hidden"]]
    return sum(math.floor(column["width"] * 7) for column in columns) * 72 / 96 - CELL_TEXT_PADDING_POINTS


def min_quantity_points(size_pt: float) -> float:
    """Points the shortest quantity a quantity column must hold takes at `size_pt` (summed digit by digit,
    as the renderer measures a quantity)."""
    return sum(QUANTITY_DIGIT_EM * size_pt for _ in range(MIN_QUANTITY_DIGITS))


def _check_drawings(page: dict[str, Any], grid: dict[str, Any], theme: dict[str, Any], blocks: list[dict[str, Any]]) -> None:
    """Refuse a logo wider than its block, or a company details box whose margins leave no room inside
    its cells. Widths are drawing_width_emu, the width the renderer places them in, so a picture or text
    box never runs past its block's last column (or the print area) in Excel or LibreOffice. A logo box may
    still be taller than its block's rows: the renderer ends the logo itself where a text below it starts."""
    for index, block in enumerate(blocks):
        if block["type"] not in {"logo", "company_details"}:
            continue
        width = drawing_width_emu(grid, theme, block["col"], block["span"])
        if block["type"] == "logo":
            if round(block["logo"]["width_mm"] * EMU_PER_MM) > width:
                _refuse(
                    f"blocks[{index}].logo.width_mm",
                    f"is wider than the logo block at this font and column widths (at most {math.floor(width / EMU_PER_MM * 10) / 10:g} mm)",
                )
            continue
        height = block["rows"] * round(page["row_height_pt"] * EMU_PER_POINT)
        box = block["box"]
        left, top, right = (round(box[key] * EMU_PER_MM) for key in ("left_mm", "top_mm", "right_mm"))
        if left + right >= width or top >= height:
            _refuse(f"blocks[{index}].box", "leaves no room for the company details inside its cells")


def _check_quantity_column(grid: dict[str, Any], theme: dict[str, Any], blocks: list[dict[str, Any]]) -> None:
    """Refuse a quantity column narrower than MIN_QUANTITY_DIGITS digits at the item table's font size,
    measured the way the renderer measures each quote's quantities."""
    table_index, table = next((index, block) for index, block in enumerate(blocks) if block["type"] == "item_table")
    size = table["style"].get("size_pt") or theme["size_pt"]
    for index, column in enumerate(table["columns"]):
        if column["key"] == "quantity" and min_quantity_points(size) > cell_text_width_points(grid, column["col"], column["span"]):
            _refuse(
                f"blocks[{table_index}].columns[{index}]",
                f"the quantity column is too narrow for {MIN_QUANTITY_DIGITS} digits at {size:g} pt",
            )


def printable_rows_per_page(page: dict[str, Any], grid: dict[str, Any], theme: dict[str, Any]) -> int:
    """Most rows one A4 page of this layout can print, keeping one row spare.

    The sheet prints fit to one page wide (print_scale). Each row counts its set height plus 0.75 pt,
    times that scale, and the page keeps SPARE_ROWS_PER_PAGE unused for the rest of Excel's printed
    excess. Excel rounds its zoom down to a whole percent, which only makes rows shorter.
    """
    paper_height = A4_MM[1] if page["orientation"] == "portrait" else A4_MM[0]
    margins = page["margins_mm"]
    printable_height = (paper_height - margins["top"] - margins["bottom"]) * POINTS_PER_MM
    printed_row = (page["row_height_pt"] + PRINTED_ROW_ALLOWANCE_POINTS) * print_scale(page, grid, theme)
    return math.floor(printable_height / printed_row - SPARE_ROWS_PER_PAGE)


def _check_page_fit(
    page: dict[str, Any], grid: dict[str, Any], theme: dict[str, Any], blocks: list[dict[str, Any]], header_rows: int,
) -> None:
    """Refuse a layout whose pages cannot physically hold their rows, or whose items have no room."""
    table_index, table = next((index, block) for index, block in enumerate(blocks) if block["type"] == "item_table")
    table_header = 2 if table["currency_row"] else 1
    for index, column in enumerate(table["columns"]):
        if column["key"] == "description":
            width = _visible_width_units(grid, column["col"], column["span"])
            if width < MIN_DESCRIPTION_WIDTH_UNITS:
                _refuse(
                    f"blocks[{table_index}].columns[{index}]",
                    f"the description needs at least {MIN_DESCRIPTION_WIDTH_UNITS} visible width units, not {width:g}",
                )
    if print_scale(page, grid, theme) < MIN_PRINT_SCALE:
        _refuse("grid.columns", "are too wide to shrink onto one page width (they would print below 13 %)")
    rows_fit = printable_rows_per_page(page, grid, theme)
    for key in ("first_page_rows", "page_rows"):
        if page[key] > rows_fit:
            _refuse(f"page.{key}", f"is more rows than the paper holds at this size, margins and row height (at most {rows_fit})")
    if page["first_page_rows"] - header_rows - table_header < MIN_BODY_ROWS:
        _refuse("header.rows", f"must leave at least {MIN_BODY_ROWS} rows for the item table on the first page")
    if page["page_rows"] - (page["continuation_top_rows"] + table_header + 1) < MIN_BODY_ROWS:
        _refuse("page.continuation_top_rows", f"must leave at least {MIN_BODY_ROWS} rows for items on a later page")


def _check_layout(blocks: list[dict[str, Any]], grid: dict[str, Any]) -> None:
    counts: dict[str, int] = {}
    for block in blocks:
        counts[block["type"]] = counts.get(block["type"], 0) + 1
    for block_type in BLOCK_TYPES:
        limit = MAX_FREE_TEXT_BLOCKS if block_type == "free_text" else MAX_QUOTE_DETAILS_BLOCKS if block_type == "quote_details" else 1
        if counts.get(block_type, 0) > limit:
            _refuse("blocks", f"may have at most {limit} {block_type} block(s)")
    # Quote details may be split so the date and the title move apart; each field still prints once.
    quote_fields: set[str] = set()
    for index, block in enumerate(blocks):
        if block["type"] != "quote_details":
            continue
        for field in block["fields"]:
            if field != "blank" and field in quote_fields:
                _refuse(f"blocks[{index}].fields", f"{field} is already in another quote details block")
            quote_fields.add(field)
    for required in ("item_table", "totals"):
        if not counts.get(required):
            _refuse("blocks", f"needs a {required} block")

    header = [(index, block) for index, block in enumerate(blocks) if block["area"] == "header"]
    for position, (index, block) in enumerate(header):
        for other_index, other in header[:position]:
            rows_overlap = block["row"] <= other["row"] + other["rows"] - 1 and other["row"] <= block["row"] + block["rows"] - 1
            cols_overlap = block["col"] <= other["col"] + other["span"] - 1 and other["col"] <= block["col"] + block["span"] - 1
            if rows_overlap and cols_overlap:
                _refuse(f"blocks[{index}]", f"overlaps blocks[{other_index}] in the header")

    body = [(index, block) for index, block in enumerate(blocks) if block["area"] == "body"]
    standalone = {"item_table", "totals"}
    band: list[tuple[int, dict[str, Any]]] = []
    for position, (index, block) in enumerate(body):
        if block["beside"]:
            if position == 0:
                _refuse(f"blocks[{index}].beside", "the first body block has nothing to sit beside")
            if block["type"] in standalone or band[0][1]["type"] in standalone:
                _refuse(f"blocks[{index}].beside", "item tables and totals sit on their own")
            for other_index, other in band:
                if block["col"] <= other["col"] + other["span"] - 1 and other["col"] <= block["col"] + block["span"] - 1:
                    _refuse(f"blocks[{index}]", f"overlaps blocks[{other_index}] beside it")
            band.append((index, block))
        else:
            band = [(index, block)]
    order = [block["type"] for _, block in body]
    if order.index("totals") < order.index("item_table"):
        _refuse("blocks", "the totals block must come after the item table")
    table = next(block for block in blocks if block["type"] == "item_table")
    totals = next(block for block in blocks if block["type"] == "totals")
    amount = next(column for column in table["columns"] if column["key"] == "amount")
    amount_cols = set(range(amount["col"], amount["col"] + amount["span"]))
    if not totals["col"] <= amount["col"] <= totals["col"] + totals["span"] - 1:
        _refuse("blocks", "the totals block must cover the item table's amount column")
    if amount_cols & {totals["label_col"], totals["currency_col"]}:
        _refuse("blocks", "totals labels and currency need their own columns, not the amount column")
    if totals["label_col"] == totals["currency_col"]:
        _refuse("blocks", "totals labels and currency need separate columns")
    hidden = {index + 1 for index, column in enumerate(grid["columns"]) if column["hidden"]}
    for index, block in enumerate(blocks):
        if set(range(block["col"], block["col"] + block["span"])) <= hidden:
            _refuse(f"blocks[{index}]", "sits only on hidden grid columns")
    for column in table["columns"]:
        if column["col"] in hidden:
            _refuse("blocks", f"the {column['key']} column starts on a hidden grid column")
    if totals["label_col"] in hidden or totals["currency_col"] in hidden:
        _refuse("blocks", "totals labels and currency must be on visible grid columns")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _refuse("definition", f"repeats the key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    _refuse("definition", f"uses {name}, which is not a number")


def _parse_int(text: str) -> int:
    if len(text) > MAX_NUMBER_CHARACTERS:
        _refuse("definition", "has a number with too many digits")
    return int(text)


def _parse_float(text: str) -> float:
    value = float(text) if len(text) <= MAX_NUMBER_CHARACTERS else math.inf
    if not math.isfinite(value):
        _refuse("definition", "has a number with too many digits")
    return value


def parse_quote_template_json(raw: bytes | str) -> Any:
    """Parse definition JSON strictly: size cap, UTF-8 only, no duplicate keys or NaN."""
    if isinstance(raw, str):
        try:
            raw = raw.encode("utf-8")
        except UnicodeEncodeError:
            _refuse("definition", "contains a lone surrogate character")
    if not isinstance(raw, bytes):
        _refuse("definition", "must be JSON text")
    if len(raw) > MAX_DEFINITION_BYTES:
        _refuse("definition", f"is larger than {MAX_DEFINITION_BYTES // 1024} KiB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _refuse("definition", "is not UTF-8 text")
    if text.startswith("\ufeff"):
        _refuse("definition", "starts with a byte order mark")
    try:
        return json.loads(
            text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant,
            parse_int=_parse_int, parse_float=_parse_float,
        )
    except RecursionError:
        _refuse("definition", "is nested too deeply")
    except json.JSONDecodeError as exc:
        _refuse("definition", f"is not valid JSON (line {exc.lineno}, column {exc.colno})")


def read_quote_template(value: Any) -> dict[str, Any]:
    """Check a definition (JSON text, bytes or an already-parsed object) and return it normalised.

    The result has every optional key filled in, so two definitions that mean the same
    thing normalise to the same canonical JSON and fingerprint.
    """
    if isinstance(value, (bytes, str)):
        value = parse_quote_template_json(value)
    else:
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            _refuse("definition", "must contain only JSON values")
        try:
            size = len(encoded.encode("utf-8"))
        except UnicodeEncodeError:
            _refuse("definition", "contains a lone surrogate character")
        if size > MAX_DEFINITION_BYTES:
            _refuse("definition", f"is larger than {MAX_DEFINITION_BYTES // 1024} KiB")
        value = copy.deepcopy(value)
    root = _object(value, "definition", ("schema", "name", "page", "header", "grid", "theme", "labels", "blocks"))
    if root["schema"] != SCHEMA_ID:
        _refuse("schema", f"must be {SCHEMA_ID}")
    grid = _read_grid(root["grid"])
    header = _object(root["header"], "header", ("rows",))
    header_rows = _integer(header["rows"], "header.rows", 1, 40)
    page = _read_page(root["page"])
    if header_rows >= page["first_page_rows"]:
        _refuse("header.rows", "must leave room for the item table on the first page")
    blocks = [
        _read_block(block, index, len(grid["columns"]), header_rows)
        for index, block in enumerate(_list(root["blocks"], "blocks", 2, MAX_BLOCKS))
    ]
    _check_layout(blocks, grid)
    theme = _read_theme(root["theme"])
    _check_page_fit(page, grid, theme, blocks, header_rows)
    _check_quantity_column(grid, theme, blocks)
    _check_drawings(page, grid, theme, blocks)
    return {
        "schema": SCHEMA_ID,
        "name": _text(root["name"], "name", 60, allow_empty=False),
        "page": page,
        "header": {"rows": header_rows},
        "grid": grid,
        "theme": theme,
        "labels": _read_labels(root["labels"]),
        "blocks": blocks,
    }


def canonical_quote_template_json(definition: dict[str, Any]) -> str:
    return json.dumps(definition, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def quote_template_fingerprint(definition: dict[str, Any]) -> str:
    """SHA-256 of the normalised definition, recorded with each quote made from it."""
    return hashlib.sha256(canonical_quote_template_json(read_quote_template(definition)).encode("utf-8")).hexdigest()


def load_standard_quote_template() -> dict[str, Any]:
    """The built-in read-only Standard template that follows the bundled quotation layout."""
    return read_quote_template(STANDARD_TEMPLATE_PATH.read_bytes())
