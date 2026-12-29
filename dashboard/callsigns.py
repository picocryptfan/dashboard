"""Which country a callsign is from: the first letters as the ITU hands them out, and the parts of a country amateurs count by themselves."""
import re

# prefix or first-last, then the country. Longer prefixes win.
SERIES = """
AA-AL United States|AM-AO Spain|AP-AS Pakistan|AT-AW India|AX Australia|AY-AZ Argentina|A2 Botswana|A3 Tonga|A4 Oman|A5 Bhutan|A6 United Arab Emirates|A7 Qatar|A8 Liberia|A9 Bahrain
B China|BM-BQ Taiwan|BU-BX Taiwan|CA-CE Chile|CF-CK Canada|CL-CM Cuba|CN Morocco|CO Cuba|CP Bolivia|CQ-CU Portugal|CT3 Madeira|CU Azores|CV-CX Uruguay|CY-CZ Canada|C2 Nauru|C3 Andorra|C4 Cyprus
C5 Gambia|C6 Bahamas|C8-C9 Mozambique|DA-DR Germany|DS-DT South Korea|DU-DZ Philippines|D2-D3 Angola|D4 Cape Verde|D5 Liberia|D6 Comoros|D7-D9 South Korea|EA-EH Spain|EA6 Balearic Islands
EA8 Canary Islands|EA9 Ceuta and Melilla|EI-EJ Ireland|EK Armenia|EL Liberia|EM-EO Ukraine|EP-EQ Iran|ER Moldova|ES Estonia|ET Ethiopia|EU-EW Belarus|EX Kyrgyzstan|EY Tajikistan|EZ Turkmenistan
E2 Thailand|E3 Eritrea|E4 Palestine|E5 Cook Islands|E7 Bosnia and Herzegovina|F France|FG Guadeloupe|FK New Caledonia|FM Martinique|FO French Polynesia|FP Saint-Pierre and Miquelon|FR Réunion
FY French Guiana|G England|GD Isle of Man|GI Northern Ireland|GJ Jersey|GM Scotland|GU Guernsey|GW Wales|HA Hungary|HB Switzerland|HB0 Liechtenstein|HC-HD Ecuador|HE Switzerland|HF Poland|HG Hungary
HH Haiti|HI Dominican Republic|HJ-HK Colombia|HL South Korea|HM North Korea|HN Iraq|HO-HP Panama|HQ-HR Honduras|HS Thailand|HT Nicaragua|HU El Salvador|HV Vatican|HW-HY France|HZ Saudi Arabia
H2 Cyprus|H3 Panama|H4 Solomon Islands|H6-H7 Nicaragua|H8-H9 Panama|I Italy|IS0 Sardinia|JA-JS Japan|JT-JV Mongolia|JW Svalbard|JX Jan Mayen|JY Jordan|JZ Indonesia|J2 Djibouti|J3 Grenada|J4 Greece
J5 Guinea-Bissau|J6 Saint Lucia|J7 Dominica|J8 Saint Vincent|K United States|LA-LN Norway|LO-LW Argentina|LX Luxembourg|LY Lithuania|LZ Bulgaria|L2-L9 Argentina|M England|MD Isle of Man
MI Northern Ireland|MJ Jersey|MM Scotland|MU Guernsey|MW Wales|N United States|OA-OC Peru|OD Lebanon|OE Austria|OF-OJ Finland|OH0 Åland|OK-OL Czechia|OM Slovakia|ON-OT Belgium|OU-OZ Denmark
OX Greenland|OY Faroe Islands|PA-PI Netherlands|PJ Dutch Caribbean|PK-PO Indonesia|PP-PY Brazil|PZ Suriname|P2 Papua New Guinea|P3 Cyprus|P4 Aruba|P5-P9 North Korea|R Russia|SA-SM Sweden
SN-SR Poland|SS Egypt|ST Sudan|SU Egypt|SV-SZ Greece|SV5 Dodecanese|SV9 Crete|S2 Bangladesh|S5 Slovenia|S6 Singapore|S7 Seychelles|S9 São Tomé and Príncipe|TA-TC Turkey|TD Guatemala|TE Costa Rica
TF Iceland|TG Guatemala|TI Costa Rica|TJ Cameroon|TK Corsica|TL Central African Republic|TM France|TN Congo|TR Gabon|TT Chad|TU Ivory Coast|TY Benin|TZ Mali|T2 Tuvalu|T3 Kiribati|T4 Cuba
T5 Somalia|T6 Afghanistan|T7 San Marino|T8 Palau|UA-UI Russia|UJ-UM Uzbekistan|UN-UQ Kazakhstan|UR-UZ Ukraine|VA-VG Canada|VH-VN Australia|VO Canada|VP-VQ British overseas|VP2 British Caribbean
VP5 Turks and Caicos|VP8 Falkland Islands|VP9 Bermuda|VR Hong Kong|VT-VW India|VX-VY Canada|VZ Australia|V2 Antigua and Barbuda|V3 Belize|V4 Saint Kitts and Nevis|V5 Namibia|V6 Micronesia
V7 Marshall Islands|V8 Brunei|W United States|XA-XI Mexico|XJ-XO Canada|XP Greenland|XQ-XR Chile|XS China|XT Burkina Faso|XU Cambodia|XV Vietnam|XW Laos|XX Macao|XY-XZ Myanmar|YA Afghanistan
YB-YH Indonesia|YI Iraq|YJ Vanuatu|YK Syria|YL Latvia|YM Turkey|YN Nicaragua|YO-YR Romania|YS El Salvador|YT-YU Serbia|YV-YY Venezuela|ZA Albania|ZB Gibraltar|ZC-ZJ British overseas
ZD7 Saint Helena|ZF Cayman Islands|ZK-ZM New Zealand|ZP Paraguay|ZR-ZU South Africa|ZV-ZZ Brazil|Z2 Zimbabwe|Z3 North Macedonia|Z6 Kosovo|Z8 South Sudan|2 England|2D Isle of Man
2I Northern Ireland|2J Jersey|2M Scotland|2U Guernsey|2W Wales|3A Monaco|3B Mauritius|3C Equatorial Guinea|3D2 Fiji|3DA Eswatini|3E-3F Panama|3G Chile|3H-3U China|3V Tunisia|3W Vietnam|3X Guinea
3Y Norway|3Z Poland|4A-4C Mexico|4D-4I Philippines|4J-4K Azerbaijan|4L Georgia|4M Venezuela|4O Montenegro|4P-4S Sri Lanka|4T Peru|4U United Nations|4V Haiti|4W Timor-Leste|4X Israel|4Z Israel
5A Libya|5B Cyprus|5C-5G Morocco|5H-5I Tanzania|5J-5K Colombia|5L-5M Liberia|5N-5O Nigeria|5P-5Q Denmark|5R-5S Madagascar|5T Mauritania|5U Niger|5V Togo|5W Samoa|5X Uganda|5Y-5Z Kenya
6A-6B Egypt|6C Syria|6D-6J Mexico|6K-6N South Korea|6O Somalia|6P-6S Pakistan|6T-6U Sudan|6V-6W Senegal|6X Madagascar|6Y Jamaica|6Z Liberia|7A-7I Indonesia|7J-7N Japan|7O Yemen|7P Lesotho
7Q Malawi|7R Algeria|7S Sweden|7T-7Y Algeria|7Z Saudi Arabia|8A-8I Indonesia|8J-8N Japan|8O Botswana|8P Barbados|8Q Maldives|8R Guyana|8S Sweden|8T-8Y India|8Z Saudi Arabia|9A Croatia|9B-9D Iran
9E-9F Ethiopia|9G Ghana|9H Malta|9I-9J Zambia|9K Kuwait|9L Sierra Leone|9M Malaysia|9N Nepal|9O-9T DR Congo|9U Burundi|9V Singapore|9W Malaysia|9X Rwanda|9Y-9Z Trinidad and Tobago
KH0 Mariana Islands|KH2 Guam|KH6 Hawaii|KH7 Hawaii|KL Alaska|KP2 Virgin Islands|KP3 Puerto Rico|KP4 Puerto Rico|WH6 Hawaii|WH7 Hawaii|WL Alaska|WP3 Puerto Rico|WP4 Puerto Rico|NH6 Hawaii|NH7 Hawaii
NL Alaska|NP2 Virgin Islands|NP3 Puerto Rico|NP4 Puerto Rico|AH6 Hawaii|AL Alaska
VE1 Nova Scotia|VA1 Nova Scotia|VE2 Quebec|VA2 Quebec|VE3 Ontario|VA3 Ontario|VE4 Manitoba|VA4 Manitoba|VE5 Saskatchewan|VA5 Saskatchewan|VE6 Alberta|VA6 Alberta|VE7 British Columbia
VA7 British Columbia|VE8 Northwest Territories|VE9 New Brunswick|VO1 Newfoundland|VO2 Labrador|VY0 Nunavut|VY1 Yukon|VY2 Prince Edward Island|CY0 Sable Island|CY9 Saint Paul Island
"""


def table():
    out = {}
    for part in SERIES.replace("\n", "|").split("|"):
        if part:
            span, name = part.split(" ", 1)
            a, _, b = span.partition("-")
            for c in range(ord(a[-1]), ord((b or a)[-1]) + 1):
                out[a[:-1] + chr(c)] = name
    return out


COUNTRY = table()


def country(call):
    """'British Columbia' for VE7ABC, 'Canary Islands' for EA8/DL1ABC; '' if it can't be told."""
    call = call.upper().strip("<>")
    if call.endswith(("/MM", "/AM")):
        return "at sea" if call.endswith("/MM") else "in the air"
    parts = [p for p in call.split("/") if p and p not in ("P", "M", "A", "QRP", "R") and not p.isdigit()]
    if not parts or not re.search(r"\d", call):
        return ""
    base = min(parts, key=len)              # EA8/DL1ABC and DL1ABC/EA8: the short part says where
    return next((COUNTRY[base[:n]] for n in (3, 2, 1) if len(base) >= n and base[:n] in COUNTRY), "")
