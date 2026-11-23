# Архитектура и материалы для университетской защиты

## Компоненты

```mermaid
flowchart LR
    B[Браузер: Bootstrap 5 / HTMX / Vanilla JS] -->|Session cookie, CSRF| D[Django Templates и views]
    D -->|Django ORM| P[(PostgreSQL)]
    D --> F[Приватное файловое хранилище]
    D --> C[services/ai_client.py · httpx]
    C -->|multipart file| Y[Existing FastAPI /detect]
    C -->|JPEG + question + ID + timestamp| V[Existing FastAPI /vlm/describe]
    Y --> YOLO[Существующие YOLO / Depth]
    V --> O[Существующий Ollama / Qwen3-VL]
```

Django отвечает за аккаунты, права, файлы, CRUD, историю, аудит и аналитику.
FastAPI остаётся владельцем inference. Мобильный клиент и его API-контракты
не меняются. Обращения к AI идут только с сервера Django, не из браузера.

Анализ проходит три стадии: короткая транзакция резервирует квоту и создаёт
Analysis; HTTP-клиент вызывает AI без удержания блокировки PostgreSQL; отдельная
транзакция записывает проверенный результат. Ошибки сохраняются в Analysis.
Два режима дают два запроса/две записи, а не искусственно объединённый результат.

## ER-диаграмма PostgreSQL

```mermaid
erDiagram
    User ||--o{ UploadedImage : owns
    User ||--o{ Analysis : owns
    User ||--o{ Experiment : owns
    User o|--o{ AuditLog : acts
    UploadedImage ||--o{ Analysis : input
    Analysis ||--o{ Detection : contains
    Analysis ||--o| VLMResult : describes
    Analysis ||--o{ ExperimentAnalysis : linked
    Experiment ||--o{ ExperimentAnalysis : contains
    User {
        bigint id PK
        varchar username UK
        varchar email UK
        varchar password
        boolean is_active
        boolean is_staff
    }
    UploadedImage {
        uuid id PK
        bigint user_id FK
        varchar image
        varchar filename
        varchar title
        integer width
        integer height
        integer file_size
        datetime uploaded_at
    }
    Analysis {
        uuid id PK
        bigint user_id FK
        uuid image_id FK
        varchar model_type
        varchar model_version
        varchar status
        float processing_ms
        integer image_width
        integer image_height
        text notes
        boolean is_public
        datetime created_at
    }
    Detection {
        uuid id PK
        uuid analysis_id FK
        varchar class_name
        float confidence
        float x1
        float y1
        float x2
        float y2
    }
    VLMResult {
        uuid id PK
        uuid analysis_id FK
        text description
        float processing_ms
        datetime created_at
    }
    Experiment {
        uuid id PK
        bigint owner_id FK
        varchar title
        text description
        varchar model_type
        varchar question
        varchar status
        datetime created_at
        datetime updated_at
    }
    ExperimentAnalysis {
        uuid id PK
        uuid experiment_id FK
        uuid analysis_id FK
    }
    AuditLog {
        uuid id PK
        bigint actor_id FK
        varchar action
        varchar object_type
        varchar object_id
        datetime created_at
    }
```

Группы, разрешения, сессии и таблицы django-axes создаются штатными миграциями
Django/axes. Email дополнительно имеет unique index по `Lower(email)`.
Detection ограничивает confidence `[0,1]` и порядок/неотрицательность координат.
ExperimentAnalysis имеет unique `(experiment, analysis)`.

## Use Case Diagram

```mermaid
flowchart LR
    G[Guest] --> L([Изучить проект])
    G --> P([Посмотреть опубликованный результат])
    G --> R([Зарегистрироваться / войти])
    U[User] --> R
    U --> I([Загрузить и управлять своими снимками])
    U --> A([Запустить YOLO / VLM])
    U --> H([История, заметки, повторный анализ])
    U --> E([CRUD экспериментов])
    U --> S([Личная аналитика и профиль])
    AD[Admin] --> I
    AD --> A
    AD --> E
    AD --> M([Роли и блокировки обычных пользователей])
    AD --> PU([Публикация результатов])
    AD --> AU([Общая аналитика / аудит / AI health])
    SU[Superuser] --> M
    SU --> SA([Управление суперпользователями])
```

Сервер проверяет владельца в queryset и не принимает owner/role из пользовательской
формы. Участники эксперимента выбираются только из результатов его владельца
и соответствующей модели. Обычный Admin не повышает права до суперпользователя.

## Пример полного CRUD

1. Зарегистрироваться по email, войти и открыть AI Demo.
2. Создать: загрузить JPEG/PNG с названием. Получить UUID и приватную страницу.
3. Прочитать: открыть снимок; приватный file URL требует текущую сессию владельца.
4. Обновить: изменить название снимка.
5. Запустить YOLO и VLM. Сохранение автоматическое; история содержит два Analysis.
6. Создать эксперимент, выбрать модель и свои результаты этой модели.
7. Открыть эксперимент и отредактировать описание/статус/вопрос/состав результатов.
8. Открыть аналитику: данные/сравнение вычислены ORM из PostgreSQL.
9. Удалить эксперимент через подтверждение — результаты и снимок остаются.
10. Удалить результат — снимок остаётся; удалить снимок — связанные результаты
    и приватный файл удаляются после commit.

Второй пользователь получает 404 по чужим UUID, включая скачивание файла.
Все небезопасные операции используют POST с CSRF.

## Пример AI Integration

YOLO получает multipart `file`; пример **контрактной фикстуры**, не inference:

```json
{"image_width":200,"image_height":100,"processing_ms":17,"detections":[{"class_name":"person","confidence":0.91,"bbox":[10,5,100,90]}]}
```

После проверки создаются Analysis и Detection. SVG использует `viewBox="0 0 200 100"`,
а рамка — xyxy `[10,5,100,90]`. Имена и confidence доступны также в HTML-таблице.

VLM получает multipart `image` с JPEG ≤768 КиБ и стороной ≤768 px, `question`,
UUID `request_id`, `captured_at` с часовым поясом. Пример **контрактной фикстуры**:

```json
{"request_id":"тот-же-UUID","status":"success","description":"На снимке человек рядом с дверью.","model":"qwen3-vl:2b-instruct","processing_ms":1020,"image_width":200,"image_height":100}
```

Description сохраняется в VLMResult и выводится с HTML escaping. Фикстуры
применяются только тестами/HTTP smoke. В обычном запуске сайт всегда вызывает
настроенный FastAPI и не подставляет такие данные.

## Проверка и ограничения

См. [VERIFICATION.md](VERIFICATION.md) и [скриншоты](screenshots/README.md).
Синхронный inference занимает worker Django. Аварийная остановка может оставить
status=running; повторный анализ создаёт новую запись. Фоновая durable queue,
многоузловое файловое хранилище и оценка точности моделей не входят в реализацию.
