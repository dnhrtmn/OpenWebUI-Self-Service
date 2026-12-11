import re
def extract_frontmatter(content):
    # vereinfachte Nachbildung des Open-WebUI-Parsers (Docstring-Kopf, key: value)
    out = {}
    m = re.match(r'\s*"""(.*?)"""', content, re.S)
    if m:
        for line in m.group(1).splitlines():
            mm = re.match(r'^\s*([a-z_]+):\s*(.*)\s*$', line, re.I)
            if mm:
                out[mm.group(1).lower()] = mm.group(2)
    return out
