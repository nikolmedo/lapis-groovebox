"""Print the version that follows another: bump.py v1.2.3 {patch,minor,major}"""

import sys

PARTS = ("major", "minor", "patch")


def bump(version, part):
    numbers = [int(n) for n in version.removeprefix("v").split(".")]
    i = PARTS.index(part)
    numbers[i:] = [numbers[i] + 1] + [0] * (2 - i)
    return ".".join(map(str, numbers))


if __name__ == "__main__":
    print(bump(*sys.argv[1:]))
