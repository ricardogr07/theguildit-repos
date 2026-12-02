"""Read mounted credentials only inside the non-root application process."""
import os
from pathlib import Path
import sys
from urllib.parse import quote


def configured_environment(environment):
    env = dict(environment)
    role = env.get('GUILDIT_DATABASE_ROLE', 'reader')
    if role not in {'reader', 'writer'}:
        raise ValueError('GUILDIT_DATABASE_ROLE must be reader or writer')
    password = Path(env['GUILDIT_DATABASE_PASSWORD_FILE']).read_text().rstrip('\r\n')
    if not password:
        raise ValueError('Empty database credential')
    env['GUILDIT_POSTGRES_DSN'] = (
        f'postgresql://guildit_{role}:{quote(password, safe="")}@db:5432/guildit'
    )
    key = Path(env['GUILDIT_QDRANT_API_KEY_FILE']).read_text().rstrip('\r\n')
    if not key:
        raise ValueError('Empty Qdrant credential')
    env['GUILDIT_QDRANT_API_KEY'] = key
    return env


if __name__ == '__main__':
    os.execvpe(sys.argv[1], sys.argv[1:], configured_environment(os.environ))
