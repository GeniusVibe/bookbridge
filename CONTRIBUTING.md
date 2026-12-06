# Как помочь проекту

1. Установите зависимости: `python -m venv .venv`, затем `.venv/Scripts/pip install -r requirements.txt` (Mac: `.venv/bin/pip`).
2. Запустите тесты: `python -m unittest discover -s tests` и `npm ci --prefix tests && npm test --prefix tests`.
   Тесты на настоящих книгах пропускаются, если папки `samples/classics` нет: книги в репозиторий не входят. Для полной проверки положите туда свои книги из общественного достояния (например, с Project Gutenberg).
3. Правила кода — в [AGENTS.md](AGENTS.md) и [docs/PLAN.md](docs/PLAN.md): единый источник настроек `config.json`, без жёстко заданных чисел и дублей, оригиналы книг не меняются.
4. Откройте pull request с описанием и результатом проверок.

Отправляя изменения, вы соглашаетесь распространять их по лицензии [AGPL-3.0](LICENSE).
