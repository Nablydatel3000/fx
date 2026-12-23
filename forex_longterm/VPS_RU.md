# Ubuntu 24.04 x86_64 · порядок действий владельца

Нужны systemd с cgroup v2, Python 3.12+, tzdata, ca-certificates, стандартные утилиты Ubuntu и SSH-пользователь с sudo. MT5 имеет приоритет. Никаких действий с другими службами. Этапы ниже разделены. Установку выполнять только после проверки нагрузки и разрешения владельца.

## 1. Проверка без установки

Передать в домашнюю папку через SCP три файла — forex-longterm-1.0.2.tar.gz, forex-longterm-1.0.2.tar.gz.sha256 и проверенный FxPro_EURUSD_M1.zip. Сверить хеш пакета также с контрольной суммой из чата. Войти как обычный пользователь, не root. Для распаковки использовать новый каталог.

```bash
cd "$HOME"
sha256sum -c forex-longterm-1.0.2.tar.gz.sha256 &&
mkdir fx-check-102 &&
tar -xzf forex-longterm-1.0.2.tar.gz -C fx-check-102 &&
cd fx-check-102/forex_longterm
set -o pipefail
./vps-test.sh "$HOME/FxPro_EURUSD_M1.zip" | tee "$HOME/fx-benchmark.jsonl"
```

Скрипт требует минимум 512 МиБ MemAvailable и 400 МиБ на /tmp, отсутствие работающего forex-longterm и подтверждение sudo для systemd-run. Он создаёт временный unit forex-longterm-benchmark с UID текущего пользователя, запрещает сеть, не читает почту и не использует БД службы. Запускать только в согласованное окно. Если терминал испытывает нехватку ресурсов, из второго сеанса выполнить `sudo systemctl stop forex-longterm-benchmark.service`. Предельное время 45 минут. Отчёт идёт в stdout, временные результаты удаляются по завершении. Не продолжать при ненулевом коде, отсутствии строки export, превышении бюджета, ошибках cgroup или ухудшении работы MT5. Сверить limits, nice, strict=true, rows=999505, control=564 сделки, jobs=28 и 22, accounts=24, current и peak в байтах. Сохранить итоговый key. Время следующего шага выбирает владелец.

## 2. Установка и отдельная проверка почты

```bash
cd "$HOME/fx-check-102/forex_longterm"
sudo ./install.sh "$HOME/FxPro_EURUSD_M1.zip"
sudo systemd-analyze verify /etc/systemd/system/forex-longterm.service
sudo systemctl show forex-longterm.service -p ActiveState -p UnitFileState -p CPUQuotaPerSecUSec -p MemoryMax -p MemorySwapMax -p Nice
sudo forex-longterm-mail-test
```

После первой установки ожидаются inactive и disabled. Установщик создаёт системную группу forex-longterm-data, сохраняет локальную копию проверенного архива с доступом 0640 для root и этой группы и переключает current. Проверить, что в группе нет посторонних. Отличающийся архив не перезаписывается. Конфигурация почты не меняется. Последняя команда отправляет одно настоящее тестовое письмо и не запускает исследование. Проверить получение в ящике. Требуются FX_SMTP_HOST, FX_SMTP_USER (адрес отправителя), FX_SMTP_PASSWORD и FX_MAIL_TO в формате EnvironmentFile systemd. Пароли не вводить в командную строку. Порт 465, TLS с проверкой цепочки и имени. Не использовать вывод окружения для диагностики.

## 3. Только после отдельного разрешения на массовое исследование

Пока разрешения нет, этот раздел пропустить. После фактических проверок владелец через `sudoedit /etc/forex-longterm.approval` записывает JSON с ключом из строки export для этой версии. Права root:root 0644 для чтения DynamicUser, секретов в этом файле нет. Пример структуры, заполнители недействительны.

```json
{"fxpro_review":"KEY","load_review":"KEY","owner":"KEY","search":"KEY"}
```

Не подтверждать заочно. Прежние журналы MT5 и точные тарифы пока не сверены. Неизвестный или старый ключ не допускает поиск. До первого запуска убедиться, что нет старой БД с другой версией. Не удалять старые исследования.

```bash
sudo forex-longterm-start
sudo forex-longterm-status
sudo journalctl -u forex-longterm.service -n 30 --no-pager
sudo forex-longterm-report
```

Отчёт появляется после первого завершённого расчёта. Состояние и экспорт хранятся в /var/lib/forex-longterm. Остановка только этой службы — `sudo forex-longterm-stop`. Для продолжения с контрольной точки после устранения причины остановки повторить start. Автозапуск после перезагрузки установщик не включает. Обновление и откат описаны в README.md.
