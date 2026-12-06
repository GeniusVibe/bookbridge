"""Two independently selectable local reference adapters. No network access is needed."""
import re
import pluggy

hookimpl = pluggy.HookimplMarker('bookbridge')


class Language:
    api_version = 1

    @hookimpl
    def bookbridge_inspect_text(self, text, language, options):
        from py3langid import classify
        if sum(char.isalpha() for char in text) < options['min_letters']:
            return {'note': 'Для определения языка нужен более длинный фрагмент.'}
        code, _ = classify(text)
        return {'language': code, 'note': 'Статистическая подсказка; короткий или смешанный текст может определяться неверно.'}


class Hyphenation:
    api_version = 1

    @hookimpl
    def bookbridge_inspect_text(self, text, language, options):
        import pyphen
        lang = pyphen.language_fallback(language.replace('-', '_'))
        if not lang:
            return {'note': 'Для этого языка словарь переносов не установлен.'}
        dictionary = pyphen.Pyphen(lang=lang)
        words = list(dict.fromkeys(word for word in re.findall(r'[^\W\d_]+', text, re.UNICODE) if len(word)>=options['min_word_length']))[:options['max_words']]
        return {'language': lang, 'words': [{'original': word, 'hyphenated': dictionary.inserted(word, hyphen=options['separator'])} for word in words],
                'note': 'Предпросмотр словарных переносов. Документы не изменены.'}
