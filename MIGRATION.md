# Переезд QazaqCinema и QazaqMusic на другой Linux VPS

Сценарий для того же домена, бота и каналов, с коротким окном обслуживания.
Все команды выполняйте в Bash из корня проекта, если явно не указано другое.
На новом хосте нужен **пустой** проект Compose. Старый сервер и его тома
сохраняйте до проверки нового и первого успешного резервного копирования.
Не запускайте две копии бота, worker или планировщика одновременно.
Не используйте `down -v`, `down --clean` или очистку томов.

## 1. Заранее

1. Уменьшите TTL записей A и AAAA основного и старых доменов до 300 секунд
   хотя бы за один прежний TTL. Запишите прежние адреса. Проверьте DNS у CDN,
   если он используется. Подготовьте SSH с ключом и сверьте отпечаток нового хоста.
2. На новом сервере установите Docker и Compose v2. Откройте SSH для администрирования
   и TCP 80/443 для сайта. БД и Redis не публикуйте наружу. Проверьте `df -h`,
   `free -h`, `timedatectl`. Нужен запас под образы, архивы, базу и распаковку.
   См. [DEPLOY.md, разделы 0–4](DEPLOY.md).
3. На старом запишите `git rev-parse HEAD`, проверьте `git status --short`,
   `crontab -l`, таймеры systemd, пути и часовой пояс. Проверьте последнюю
   полную копию из раздела 5 DEPLOY.md. Команда `./start.sh backup` сохраняет
   только БД. Убедитесь, что доступны аккаунт поиска Telegram, его номер,
   двухэтапный пароль и данные приложения с [my.telegram.org](https://my.telegram.org/apps).
4. На новом клонируйте репозиторий с ключом чтения и выберите тот же коммит.
   Не совмещайте переезд с обновлением версии. Пример для пользователя root,
   пути замените своими. Каталог переноса должен быть новым и вне репозитория.

```bash
git clone git@github.com:Bekzaat17/qazaqcinema.git
cd qazaqcinema
git switch --detach SHA_СТАРОГО_СЕРВЕРА
mkdir -m 700 "$HOME/qc-transfer"
```

На **обоих** хостах в каждом новом терминале из каталога проекта определите функции.

```bash
set -euo pipefail
umask 077
D="$HOME/qc-transfer"
dc() { ENV_FILE=.env.prod docker compose --env-file .env.prod -f docker-compose.yml "$@"; }
sql() { dc exec -T postgres sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At'; }
counts() {
  echo 'SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM tracks),
    (SELECT count(*) FROM playlists), (SELECT count(*) FROM user_tracks),
    (SELECT count(*) FROM payment_requests), (SELECT version_num FROM alembic_version);' | sql
}
```

На **старом** задайте новый адрес и скопируйте конфигурацию по SSH.

```bash
NEW=root@NEW_IP
mkdir -m 700 "$D"
scp .env.prod "$NEW:qc-transfer/env.prod"
```

На **новом** до остановки старого соберите образы. Не запускайте пока сервисы приложения.

```bash
install -m 600 "$D/env.prod" .env.prod
dc config --quiet
dc pull postgres redis
dc build api bot migrate worker web
dc up -d --wait postgres
echo "SELECT count(*) FROM pg_tables WHERE schemaname='public';" | sql
```

Последний ответ должен быть 0. Иначе остановитесь и выделите пустую БД.
Сохраните прежние BOT_TOKEN, секрет вебхука, PUBLIC_ORIGIN, ID каналов,
платёжные ключи и пароли БД. Не публикуйте конфиг, архивы или вывод `dc config`.

## 2. Окно обслуживания на старом сервере

Предупредите пользователей, приостановите импорт на Mac и новые рассылки.
Завершите платежи и обработку чеков. При регистрации вебхука бот вызывает
`drop_pending_updates=True`. Сообщения и платежные уведомления за время
простоя могут потеряться. После перехода сверьте операции у платёжного провайдера.
Временно отключите связанные с проектом задания cron и мониторинг с автозапуском.
Дождитесь завершения текущих заданий. Для REDIS_DB=0 выполните команды ниже,
при другом номере замените 0. Состояние диалогов и временные кэши Redis
на новый хост не переносятся.

```bash
dc stop web bot api
dc exec -T redis redis-cli -n 0 LLEN broadcast:pending
dc exec -T redis redis-cli -n 0 LLEN broadcast:processing
```

Дождитесь двух нулей, пока worker ещё работает. При ошибке или зависшей
очереди разберитесь с ней до продолжения. Затем сделайте финальный снимок.

```bash
dc stop worker
counts > "$D/counts.txt"
dc exec -T postgres sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$D/db.dump"
dc run --rm --no-deps -T --entrypoint tar api -C /app/uploads -czf - . > "$D/uploads.tgz"
dc run --rm --no-deps -T --entrypoint tar web -C /data -czf - . > "$D/caddy.tgz"
(cd "$D" && sha256sum db.dump uploads.tgz caddy.tgz counts.txt > SHA256SUMS)
scp "$D"/{db.dump,uploads.tgz,caddy.tgz,counts.txt,SHA256SUMS} "$NEW:qc-transfer/"
```

Том uploads содержит постеры и картинки. Caddy хранит закрытые ключи TLS
в /data. Конфигурация генерируется из проекта. Аудио и фильмы остаются
в Telegram, идентификаторы переносятся с PostgreSQL. Не копируйте том
music_search, файл session.json, сессию Mac и каталог .music.

## 3. Восстановление на новом сервере

```bash
(cd "$D" && sha256sum -c SHA256SUMS)
dc exec -T postgres sh -c 'pg_restore --single-transaction --exit-on-error --no-owner --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$D/db.dump"
dc run --rm --no-deps -T --entrypoint tar api -C /app/uploads -xzf - < "$D/uploads.tgz"
dc run --rm --no-deps -T --entrypoint tar web -C /data -xzf - < "$D/caddy.tgz"
counts > "$D/restored.txt"
diff -u "$D/counts.txt" "$D/restored.txt"
dc up -d api
dc ps -a
```

При расхождении счётчиков или ошибке миграции не переключайте DNS.
Дождитесь запуска API. В интерактивном SSH-терминале выполните

```bash
./start.sh music-login
```

Введите прежние api_id и api_hash, номер **аккаунта поиска**, код Telegram
и при необходимости пароль 2FA. Новое API-приложение не требуется. Сессия
создаётся в томе music_search на новом хосте. Повторный вход после рядового
обновления с тем же томом не нужен. У аккаунта поиска должно быть право
публикации в BOT_MUSIC_CHANNEL_ID для резервного переноса. У бота должны
остаться права публикации, редактирования и удаления сообщений в архиве.
Без авторизации локальные песни всё равно находятся, поэтому одного такого
теста мало.

## 4. Переключение и проверка

На новом запустите web, проверьте сертификат и API до изменения DNS.

```bash
dc up -d web
curl -fsS --resolve qazaqcinema.kz:443:NEW_IP https://qazaqcinema.kz/api/health
```

Подставьте реальный IP. При успешном ответе обновите A и AAAA
(удалите старую AAAA, если IPv6 на новом VPS нет), проверьте старые
домены и адрес origin в CDN. После переключения запустите остальные службы.

```bash
./start.sh prod
dc ps -a
dc logs --tail=40 bot worker api
curl -fsS https://qazaqcinema.kz/api/health
curl -fsS https://qazaqcinema.kz/sitemap.xml -o /dev/null
```

- Проверьте `status:ok`, успешный выход migrate, вебхук при HTTPS и отсутствие
  принудительного polling. Отправьте /start, откройте Mini App, постеры,
  фильм, профиль, подписку, избранное и плейлист.
- При остановленном импорте на Mac найдите заведомо отсутствующую в базе
  песню из доступного канала. На разрешённом тестовом аудио проверьте выдачу
  в личный чат, запись в архив и последующий локальный поиск. Проверьте волну.
- Восстановите по [DEPLOY.md, разделы 5–8](DEPLOY.md) скрипты
  /root/backup_qazaqcinema.sh, /root/monitor_qazaqcinema.sh, отчёт
  /root/searchconsole_report.py, его зависимости, права, rclone, каталоги логов,
  logrotate и расписания. Сначала проверьте облачную папку и перенесите
  историю копий. Запуск rclone sync с пустой папкой может удалить старые копии.
  Устаревший Google Indexing API для каталога не включайте.
- Убедитесь, что полный бэкап восстанавливается, мониторинг и отчёты работают,
  в 03:30 по Алматы обновились подборки. Возобновите импорт. После проверки
  отзовите в Telegram только старую сессию поиска, верните TTL, уберите
  временные копии с секретами и выведите из эксплуатации старый сервер.
  Перед будущим обновлением вернитесь на ветку main через `git switch main`
  и обновляйте по DEPLOY.md.

## 5. Откат

Остановите новый мониторинг и на новом хосте выполните `dc stop web bot api worker`.
Если новых записей ещё не было, верните DNS и запустите на старом
`dc up -d postgres redis api bot worker web`. Проверьте вебхук, поиск, платежи
и только потом верните старый мониторинг. Если на новом уже принимали данные,
сначала сохраните обе базы, сверяйте платежи и перенесите актуальный снимок
и uploads обратно в чистое окружение по шагам 2–3. Не запускайте устаревшую
базу поверх новых операций.
