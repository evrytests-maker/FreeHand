# FreeHand — кеш для GPT‑6.2 и GPT‑6.3

Неофициальный форк [Microsoft FreeHand](https://github.com/microsoft/FreeHand). Я изменил то, как CLI отправляет
постоянные инструкции: вместо поля `instructions` они идут первым сообщением `developer`. Так OpenAI может
[использовать кеш](https://developers.openai.com/api/docs/guides/prompt-caching/) и для этой части запроса.
Текст инструкций и сохранённая история не меняются.

[Оригинальный README](README.orig.md) · [Что изменилось](https://github.com/microsoft/FreeHand/issues/582) ·
[Настройки](docs/config.md#caching-the-session-prompt) · [Исходный код установщика](scripts/install-fork.py)

## Установить или перейти с оригинальной версии

Нужны [uv](https://docs.astral.sh/uv/getting-started/installation/) и Git. На Windows —
[Git for Windows](docs/windows.md). Закройте FreeHand и `freehand web`. В терминале или PowerShell выполните:

```sh
uv run --isolated --no-project --python 3.12 https://raw.githubusercontent.com/evrytests-maker/FreeHand/main/scripts/install-fork.py
```

Скрипт устанавливает CLI или заменяет `freehand-ai`, установленный через `uv tool`. Установки через pipx, pip
и Desktop не заменяет. При первой установке выполните `freehand login` для ChatGPT или `freehand login openai`
для API‑ключа.

**Кеш включается и для новых, и для существующих чатов.** Если форк уже установлен, повторите команду выше,
затем откройте нужный чат в `freehand`. Начинать новый чат не нужно. Скрипт обновляет только настройки,
не меняя переписку, историю, проекты и авторизацию. Первый запрос после смены префикса может быть без кеша.
`/usage` продолжит учитывать предыдущие запросы.

- В старых чатах настройка добавляется только для трёх моделей из таблицы ниже на официальном OpenAI Responses.
  Явное `"cache_instructions": false`, сторонние подключения и режим Persistent остаются без изменений.
- Если чат занят, завершите работу в нём и повторите команду. У уже обновлённых чатов копии не дублируются.
- В `~/.freehand` (или `FREEHAND_HOME`) сохраняются копия прежнего `config.json` и резервные настройки чатов
  в `session-configs-…/<ID>/config.json`. Скрипт выводит путь к копиям.

Чтобы отключить патч, задайте `"cache_instructions": false` в `config.json` профиля для новых чатов или
в `sessions/<ID>/config.json` для отдельного чата. Возврат к официальному CLI:
`uv tool install --reinstall --python 3.12 freehand-ai`.

## Что показали мои тесты

48 запросов: 3 модели × 2 подключения (ChatGPT и ключ OpenAI) × 2 варианта × 4 запроса.
В каждой паре я давал одинаковую таблицу и просил короткие ответы. Все 48 ответов совпали с ожидаемыми.
Доля кеша — сумма `cached_tokens` / сумма `input_tokens`. Для обоих подключений результаты совпали.

| Модель | Повторы: оригинал → форк | С учётом первого запроса | Дополнительно из кеша на повтор |
|---|---:|---:|---:|
| GPT‑6.3 Astra | 75,12% → **98,37%** | 56,76% → 74,33% | 485 токенов |
| GPT‑6.2 Astra | 75,24% → **98,38%** | 56,85% → 74,33% | 485 токенов |
| GPT‑6.2 Sol | 75,24% → **98,38%** | 56,85% → 74,33% | 485 токенов |

p.s длинные тесты пока не проводил, но текущие результаты уже меня радуют
