"""Feste Vorlagen für den Pioneer-Export (aus echten Rekordbox-Sticks gewonnen, nicht veränderbar).

Erzeugt, nicht von Hand ändern. Enthält die unveränderlichen Tabellen der export.pdb (Farben,
Spaltenlisten), exportExt.pdb sowie die Geräte-Einstellungsdateien."""
import base64
import zlib

def _b(text):
    return zlib.decompress(base64.b64decode(text))


CONSTANT_ROWS = {
    6: [
        bytes.fromhex('00000000000100000b50696e6b000000'),
        bytes.fromhex('000000000002000009526564'),
        bytes.fromhex('00000000000300000f4f72616e676500'),
        bytes.fromhex('00000000000400000f59656c6c6f7700'),
        bytes.fromhex('00000000000500000d477265656e0000'),
        bytes.fromhex('00000000000600000b41717561000000'),
        bytes.fromhex('00000000000700000b426c7565000000'),
        bytes.fromhex('00000000000800000f507572706c6500'),
    ],
    16: [
        bytes.fromhex('0100800090120000faff470045004e0052004500fbff0000'),
        bytes.fromhex('0200810090140000faff410052005400490053005400fbff'),
        bytes.fromhex('0300820090120000faff41004c00420055004d00fbff0000'),
        bytes.fromhex('0400830090120000faff54005200410043004b00fbff0000'),
        bytes.fromhex('05008500900e0000faff420050004d00fbff0000'),
        bytes.fromhex('0600860090140000faff52004100540049004e004700fbff'),
        bytes.fromhex('0700870090100000faff5900450041005200fbff'),
        bytes.fromhex('0800880090160000faff520045004d004900580045005200fbff0000'),
        bytes.fromhex('0900890090120000faff4c004100420045004c00fbff0000'),
        bytes.fromhex('0a008a0090260000faff4f0052004900470049004e0041004c002000410052005400490053005400fbff0000'),
        bytes.fromhex('0b008b00900e0000faff4b0045005900fbff0000'),
        bytes.fromhex('0c008d00900e0000faff430055004500fbff0000'),
        bytes.fromhex('0d008e0090120000faff43004f004c004f005200fbff0000'),
        bytes.fromhex('0e00920090100000faff540049004d004500fbff'),
        bytes.fromhex('0f00930090160000faff4200490054005200410054004500fbff0000'),
        bytes.fromhex('1000940090180000faff460049004c0045004e0041004d004500fbff'),
        bytes.fromhex('1100840090180000faff50004c00410059004c00490053005400fbff'),
        bytes.fromhex('1200980090200000faff48004f00540020004300550045002000420041004e004b00fbff'),
        bytes.fromhex('1300950090160000faff48004900530054004f0052005900fbff0000'),
        bytes.fromhex('1400910090140000faff530045004100520043004800fbff'),
        bytes.fromhex('1500960090180000faff43004f004d004d0045004e0054005300fbff'),
        bytes.fromhex('16008c00901c0000faff4400410054004500200041004400440045004400fbff'),
        bytes.fromhex('1700970090220000faff44004a00200050004c0041005900200043004f0055004e005400fbff0000'),
        bytes.fromhex('1800900090140000faff46004f004c00440045005200fbff'),
        bytes.fromhex('1900a10090160000faff440045004600410055004c005400fbff0000'),
        bytes.fromhex('1a00a20090180000faff41004c00500048004100420045005400fbff'),
        bytes.fromhex('1b00aa0090180000faff4d00410054004300480049004e004700fbff'),
    ],
    17: [
        bytes.fromhex('0100010063010000'),
        bytes.fromhex('0200020002000400'),
        bytes.fromhex('0300030003000500'),
        bytes.fromhex('0400040001000600'),
        bytes.fromhex('1100050063000200'),
        bytes.fromhex('0500060005000300'),
        bytes.fromhex('0600070063010000'),
        bytes.fromhex('0700080063010000'),
        bytes.fromhex('0800090063010000'),
        bytes.fromhex('09000a0063010000'),
        bytes.fromhex('0a000b0063010000'),
        bytes.fromhex('0b000c0063010000'),
        bytes.fromhex('0d000f0063010000'),
        bytes.fromhex('1800110063000700'),
        bytes.fromhex('1400120063000100'),
        bytes.fromhex('0e00130004010000'),
        bytes.fromhex('0f00140006010000'),
        bytes.fromhex('1000150063010000'),
        bytes.fromhex('1300160063000800'),
        bytes.fromhex('1200170063010000'),
        bytes.fromhex('1b001a0063030000'),
    ],
    18: [
        bytes.fromhex('0800090001000000'),
        bytes.fromhex('09000a0001000000'),
        bytes.fromhex('0a000b0001000000'),
        bytes.fromhex('0f000d0001000000'),
        bytes.fromhex('0d000f0001000000'),
        bytes.fromhex('1700100001000000'),
        bytes.fromhex('1900000000010000'),
        bytes.fromhex('0100060001000000'),
        bytes.fromhex('0600050001000000'),
        bytes.fromhex('1a00010000050000'),
        bytes.fromhex('0200020000070000'),
        bytes.fromhex('0300030000090000'),
        bytes.fromhex('0e00080000080000'),
        bytes.fromhex('0b000c0000040000'),
        bytes.fromhex('1600110000030000'),
        bytes.fromhex('1500070002060000'),
        bytes.fromhex('0500040000020000'),
    ],
}

FILES = {
    'exportExt.pdb': _b(
        'eNrtnT1v21YUQEk+SZYty7KsOG7rFGJbOW2CFOmQsYPruB9DHRiwExRoBrMSYRORSEEiUWTTmDFZioz5IRkydGiB/oj+gA4dMnQI'
        'wPKZz/R7aqyhk4ycAxzbNO+V+HT1BJBXJC0rY9WyFrNf65nlzJJ1jpNpa8p1QinXVVROWf3vSuZCZlXFLln5Yy+qmOXMmlLmrmTW'
        'lTKvldnIN+n0MdYym0oAAAAAAAAA+P/YU/v6ip78kbbT9l8i/3+apkKar07b/6SIiIiIiIiIOG9ypAMAAAAAAADg3UVo3+2/qP8v'
        '6P8jIiIiIiIi0v8HAAAAAAAAgLmmrF3L76L+f5n+PyIiIiIiIiL9fwAAAAAAAACYaxbUNQCqM/r/Z/f0o/+PiIiIiIiIeDn7/1W1'
        '/3/Fys8DkFybiE516Wn5mlqeVKyL7htoi/ZW/Vs/HPnifN2k4r71/oIS0b658VU36LnfRclYS5pUto0cW23XWc6u7w//m3Nk5Djq'
        'OoZ5zvXGod89CSM9fmLEC3X+Qx7/Wete4u4G466WIXNeGDklda5EnvP5h1/3/W48iqY3Lct7ZeSV1bGWs/HseOOxu5eMg66+fX8a'
        'ORVVnzynUzsceUNz2/RDNnnOYlGXmxt3o8EwCv0wHuvP4RY5KtZaKp5jq37wOIxPjHFsG/FyoabFP4i6Xt+IPzLiZU2WtTHs+F5s'
        'jmFixMt1da0mB8lPrnytpmpi5MiarGiv7b4/6ibjcRCF+rhfGTmyHg1tHPuBp79VZC2MeFmLVW0cu97o0VQtHD1e1rqpPf794dAf'
        'mXPE0WsnF9aK2t1YPwjixIuNIchaFDkq1mpp497zgtD9ph9FI2OOGDm2mut5zq3NA78bhb3prNO6GHlyYV2bW99HSXhszMUXRrxc'
        'c7WIv7G+l035e8HxSWzOESNH1nGjyPm0uReNwiA8FlpNjHhZw/e098pOEvR7bjI9R4SeI+v4vrZd+773yD0MBlOfX0aOrOUH+tw9'
        'fZ5e9LPx/toW09dV3Szqefuj+2EcxH2/596N+skg1MZ0VPy9efb5q9f0cZYxGGSTWHCwGgAAAOAd52G5U/679LL0pPRDqVN6LV6K'
        'J+JQdETaSBuvnV+dp85D55bzxv7Dfm6f2HfsN9Zv1vOstf9F3stP9f2npRn9/0XO/0dERERERETk/H8AAAAAAAAAmGtq6nu0yzP6'
        '/zX6/4iIiIiIiIj0/wEAAAAAAABgrqmra2KtzOj/1+n/IyIiIiIiItL/BwAAAAAAAIC5pqHub7U6o//fUOvp/yMiIiIiIiJezv7/'
        'qtr/b2n7/7ZrdX5pfHl+PGDh7bk/tp79Lj7+pLN1XUg4mAIAAAAAAAAwZ9hq776ZWc1cm9H/b3L+PyIiIiIiIuKl7f//CzI9xPU='
    ),
    'DEVSETTING.DAT': _b(
        'eNpLYGBgCPD093N1DVJw8WLACopSs/OLUpLyK7BLM5jqWeiZM+AGCkBcEWYixAikGZkYGRmxqBFZyMAAAJBkCeE='
    ),
    'MYSETTING.DAT': _b(
        'eNpLYGBgCPD093N1DWLABYpSs/OLUpLyK3DIG+gZGBgy4AYaQFwRZiLEBKQbWxtbGhkbGxsYGRkbGoGwqQEoCERAoQYgc8ZMBgYA'
        'a/UUuw=='
    ),
    'MYSETTING2.DAT': _b(
        'eNpLYGBgCPD093N1DWLABYpSs/OLUpLyK3DIG+gZGBgy4AYaQNzY0NzMQAT4J8vAAACioAp8'
    ),
}