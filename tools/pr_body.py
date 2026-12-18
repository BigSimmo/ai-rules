"""Check a PR body file without changing it or contacting GitHub."""

import argparse
from pathlib import Path
import re


def validate_body(data: bytes) -> None:
    body = data.decode('utf-8')
    if body.startswith('\ufeff'):
        raise ValueError('save the file as UTF-8 without a byte-order mark')
    # Allow Markdown line endings, but catch shell escapes such as BEL, tab and bare CR.
    match = re.search(r'[\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)', body)
    if match:
        line = body.count('\n', 0, match.start()) + 1
        raise ValueError(f'control character U+{ord(match[0]):04X} on line {line}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('body_file', type=Path)
    args = parser.parse_args()
    try:
        validate_body(args.body_file.read_bytes())
    except OSError:
        parser.exit(1, 'Cannot read PR body file\n')
    except UnicodeError:
        parser.exit(1, 'PR body must be UTF-8\n')
    except ValueError as exc:
        parser.exit(1, f'Invalid PR body ({exc})\n')
