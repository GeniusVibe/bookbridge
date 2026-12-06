"""Crash boundary for trusted extensions, not a security sandbox."""
import json
import sys
from pathlib import Path
import pluggy

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bookbridge.plugins import entry

hookspec = pluggy.HookspecMarker('bookbridge')


class TextSpec:
    @hookspec(firstresult=True)
    def bookbridge_inspect_text(self, text, language, options):
        """Return a nonempty JSON object without changing the supplied text."""


def main():
    data = json.loads(sys.stdin.read())
    plugin = entry(data).load()()
    if getattr(plugin, 'api_version', None) != 1:
        raise ValueError('Unsupported plugin API')
    manager = pluggy.PluginManager('bookbridge')
    manager.add_hookspecs(TextSpec)
    manager.register(plugin)
    manager.check_pending()
    value = manager.hook.bookbridge_inspect_text(text=data['text'], language=data['language'], options=data['options'])
    if not isinstance(value, dict) or not value:
        raise ValueError('Empty plugin result')
    print(json.dumps(value, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Error class only: never echo input text, provider bodies or credentials.
        print(json.dumps({'error': type(error).__name__}))
        sys.exit(1)
