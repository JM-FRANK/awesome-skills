"""Pandoc citation-key checks shared by synchronization and final validation."""
import re

KEY = re.compile(r"[A-Za-z0-9_/:+$-]+(?:\.[A-Za-z0-9_/:+$-]+)*\Z")


def mask_verbatim(markdown: str) -> str:
    output = []
    fence = None
    for line in markdown.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        if fence is not None:
            output.append(re.sub(r"[^\r\n]", " ", line))
            if (marker and marker.group(1)[0] == fence[0]
                    and len(marker.group(1)) >= fence[1] and not marker.group(2).strip()):
                fence = None
        elif marker:
            fence = (marker.group(1)[0], len(marker.group(1)))
            output.append(re.sub(r"[^\r\n]", " ", line))
        else:
            output.append(re.sub(r"(`+).*?\1", lambda match: " " * len(match.group()), line))
    return "".join(output)


def body_keys(markdown: str) -> set[str]:
    return {key for span in re.findall(r"\[[^]\n]*@[^]\n]*\]", mask_verbatim(markdown))
            for key in re.findall(r"@([A-Za-z0-9_/:+$.-]+)", span)}


def invalid_key_line(markdown: str, reference_region=None) -> int | None:
    for index, line in enumerate(mask_verbatim(markdown).splitlines()):
        if reference_region and reference_region[0] <= index < reference_region[1]:
            continue
        for span in re.findall(r"\[[^]\n]*@[^]\n]*\]", line):
            for key in re.findall(r"@([^\s;,\]]+)", span):
                if not KEY.fullmatch(key):
                    return index + 1
    return None
