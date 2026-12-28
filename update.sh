#!/usr/bin/env bash
# ==============================================================================
# 🚀 Sentinel Music Server - Zero-Downtime Rebuild & Update Manager
# ==============================================================================
# Возможности:
# - Проверка и применение обновлений из GitHub или проверенных зеркал
# - Отображение списка коммитов и статистики изменений файлов (+/- строк)
# - Построчный просмотр измененных строк (--diff)
# - Безопасный stash локальных изменений перед обновлением
# - Самообновление скрипта update.sh при его изменении в репозитории
# - Бесшовный перезапуск: пересборка Docker-образа БЕЗ остановки работающего сервиса
# - Проверка состояния контейнера после перезапуска
# - Очистка неиспользуемых висячих слоев сборщика и образов Docker
# - Фоновый режим отслеживания 1-Click Update (--watch)
# ==============================================================================

set -e

# Переход в директорию скрипта
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Цветовое оформление ANSI
BOLD="\033[1m"
DIM="\033[2m"
CYAN="\033[0;36m"
GREEN="\033[0;32m"
YELLOW="\033[1;33m"
RED="\033[0;31m"
WHITE="\033[1;37m"
RESET="\033[0m"

# Отключаем цветовые коды, если вывод перенаправлен в файл или не является tty
if [ ! -t 1 ]; then
    BOLD=""
    DIM=""
    CYAN=""
    GREEN=""
    YELLOW=""
    RED=""
    WHITE=""
    RESET=""
fi

# Настройка безопасной рабочей директории Git и неинтерактивной аутентификации
git config --global --add safe.directory "$SCRIPT_DIR" 2>/dev/null || true
export GIT_TERMINAL_PROMPT=0
export GIT_ASKPASS=""
export GIT_PAGER=cat
export PAGER=cat
export GIT_EDITOR=true

# Сохраняем аргументы командной строки для корректного самообновления скрипта
SCRIPT_ARGS=("$@")

# Разбор параметров командной строки
SHOW_DIFF=0
WATCH_MODE=0
NO_LOGS=0

for arg in "$@"; do
    case "$arg" in
        --diff|-d)
            SHOW_DIFF=1
            ;;
        --watch|-w)
            WATCH_MODE=1
            ;;
        --no-logs|-n)
            NO_LOGS=1
            ;;
    esac
done

echo -e "=========================================="
echo -e " ${BOLD}🚀 Обновление Sentinel Music Server${RESET}"
echo -e "=========================================="

run_with_timeout() {
    local seconds="$1"
    shift
    if command -v timeout &>/dev/null; then
        timeout "$seconds" "$@"
    else
        "$@"
    fi
}

get_compose_cmd() {
    if [ -n "$COMPOSE_CMD" ]; then
        return 0
    fi
    if docker compose version &>/dev/null; then
        COMPOSE_CMD="docker compose"
    elif command -v docker-compose &>/dev/null; then
        COMPOSE_CMD="docker-compose"
    else
        COMPOSE_CMD=""
    fi
}

display_changelog() {
    local from_commit="$1"
    local to_commit="$2"
    local force_diff="$3"

    if ! command -v git &>/dev/null || [ ! -d ".git" ]; then
        return 0
    fi

    local current_head
    current_head=$(git -c "safe.directory=$SCRIPT_DIR" rev-parse --short HEAD 2>/dev/null || echo "unknown")

    if [ -n "$from_commit" ] && [ -n "$to_commit" ] && [ "$from_commit" != "$to_commit" ]; then
        echo -e "\n  ${CYAN}📝 Список коммитов (${BOLD}${from_commit:0:7} → ${to_commit:0:7}${RESET}${CYAN}):${RESET}"
        git --no-pager -c "safe.directory=$SCRIPT_DIR" log --pretty=format:"    • ${YELLOW}${BOLD}%h${RESET} %s ${DIM}(%cr)${RESET}" "${from_commit}..${to_commit}"
        echo ""

        echo -e "\n  ${WHITE}${BOLD}📊 Статистика изменений файлов (${GREEN}+${RESET}/${RED}-${RESET}):${RESET}"
        local diff_stat
        diff_stat=$(git --no-pager -c "safe.directory=$SCRIPT_DIR" diff --stat --color=always "${from_commit}..${to_commit}" 2>/dev/null || true)
        if [ -n "$diff_stat" ]; then
            echo "$diff_stat" | sed 's/^/    /'
        else
            echo "    (Изменения файлов отсутствуют)"
        fi
        echo ""

        # Детализированный diff измененных строк
        local total_diff_lines=0
        if [ "$force_diff" -eq 1 ]; then
            echo -e "  ${CYAN}📄 Детализированный diff измененных строк:${RESET}"
            git --no-pager -c "safe.directory=$SCRIPT_DIR" diff -U2 --color=always "${from_commit}..${to_commit}" | sed 's/^/    /'
            echo ""
        else
            total_diff_lines=$(git --no-pager -c "safe.directory=$SCRIPT_DIR" diff --numstat "${from_commit}..${to_commit}" 2>/dev/null | awk '{s+=$1+$2} END {print s+0}')
            if [ "$total_diff_lines" -gt 0 ] && [ "$total_diff_lines" -le 100 ]; then
                echo -e "  ${CYAN}📄 Детализированный diff строк (до 100 измененных строк):${RESET}"
                git --no-pager -c "safe.directory=$SCRIPT_DIR" diff -U1 --color=always "${from_commit}..${to_commit}" | sed 's/^/    /'
                echo ""
            elif [ "$total_diff_lines" -gt 100 ]; then
                echo -e "  ${DIM}💡 Изменено строк: $total_diff_lines. Чтобы увидеть полный построчный diff, запустите: ./update.sh --diff${RESET}\n"
            fi
        fi
    else
        echo -e "\n  ${CYAN}📝 Недавние коммиты (текущая версия: ${BOLD}${current_head}${RESET}${CYAN}):${RESET}"
        git --no-pager -c "safe.directory=$SCRIPT_DIR" log -n 3 --pretty=format:"    • ${YELLOW}${BOLD}%h${RESET} %s ${DIM}(%cr)${RESET}"
        echo ""
        echo -e "\n  ${WHITE}${BOLD}📊 Статистика последнего коммита (${GREEN}+${RESET}/${RED}-${RESET}):${RESET}"
        local last_stat
        last_stat=$(git --no-pager -c "safe.directory=$SCRIPT_DIR" show --stat --color=always --format= HEAD 2>/dev/null || true)
        if [ -n "$last_stat" ]; then
            echo "$last_stat" | sed 's/^/    /'
        fi
        echo ""
        if [ "$force_diff" -eq 1 ]; then
            echo -e "  ${CYAN}📄 Построчный diff последнего коммита:${RESET}"
            git --no-pager -c "safe.directory=$SCRIPT_DIR" show -U2 --color=always --format= HEAD 2>/dev/null | sed 's/^/    /'
            echo ""
        fi
    fi
}

pull_updates() {
    local branch="${1:-main}"
    local origin_url
    origin_url=$(git remote get-url origin 2>/dev/null || echo "https://github.com/blackalex1/sentinel-music-server.git")

    normalize_permissions

    local repo_path="blackalex1/sentinel-music-server"
    if [[ "$origin_url" =~ github\.com[:/]([^/]+/[^/.]+)(\.git)? ]]; then
        repo_path="${BASH_REMATCH[1]}"
    fi

    # Фиксируем исходный коммит для подсчета changelog
    OLD_HEAD=$(git rev-parse HEAD 2>/dev/null || true)

    # 1. Защита локальных правок: сохранение в stash
    local stashed=0
    if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
        echo -e "  ${YELLOW}⚠️ Обнаружены локальные изменения. Сохранение во временный stash...${RESET}"
        git stash push -m "sentinel-music-autostash-$(date +%s)" 2>/dev/null || true
        stashed=1
    fi

    echo -e ">> [1/4] 📥 Проверка доступности репозитория (ветка $branch)..."

    local fetch_success=0
    local fetched_ref=""

    # Проверяем официальный GitHub
    if run_with_timeout 4 git ls-remote "$origin_url" HEAD &>/dev/null; then
        echo -e "  ${GREEN}✅ Связь с GitHub стабильна. Скачивание обновлений...${RESET}"
        if git fetch origin "$branch"; then
            fetch_success=1
            fetched_ref="origin/$branch"
        fi
    fi

    # Резервные зеркала только при явной настройке через SENTINEL_UPDATE_MIRRORS
    if [ "$fetch_success" -ne 1 ] && [ -n "${SENTINEL_UPDATE_MIRRORS:-}" ]; then
        echo -e "  ${YELLOW}⚠️ Официальный GitHub недоступен. Проверка настроенных зеркал...${RESET}"
        IFS=',' read -ra mirrors <<< "$SENTINEL_UPDATE_MIRRORS"
        for mirror in "${mirrors[@]}"; do
            mirror=$(echo "$mirror" | xargs)
            [ -z "$mirror" ] && continue
            local host
            host=$(echo "$mirror" | sed -E 's#https?://([^/]+)/.*#\1#')
            echo "   -> Проверка зеркала: $host ..."
            if run_with_timeout 4 git ls-remote "$mirror" HEAD &>/dev/null; then
                echo -e "   ${GREEN}✅ Зеркало $host доступно! Загрузка обновлений...${RESET}"
                if git fetch "$mirror" "$branch"; then
                    fetch_success=1
                    fetched_ref="FETCH_HEAD"
                    break
                fi
            fi
        done
    fi

    if [ "$fetch_success" -ne 1 ]; then
        if [ "$stashed" -eq 1 ]; then
            echo -e "  ${CYAN}🔄 Восстановление локальных изменений из stash...${RESET}"
            git stash pop 2>/dev/null || true
        fi
        echo -e "  ${RED}❌ Ошибка: ни официальный GitHub, ни резервные зеркала не ответили на запрос.${RESET}"
        echo "Пожалуйста, проверьте интернет-соединение или настройки DNS."
        exit 1
    fi

    normalize_permissions

    if ! git reset --hard "$fetched_ref"; then
        echo -e "  ${RED}❌ Ошибка: не удалось применить обновления (${fetched_ref}).${RESET}"
        echo -e "  ${YELLOW}💡 Если возникла ошибка прав в data/, выполните: sudo chown -R 1000:\$(id -g) data && sudo chmod -R u+rwX,g+rwX data${RESET}"
        if [ "$stashed" -eq 1 ]; then
            echo -e "  ${CYAN}🔄 Восстановление локальных изменений из stash...${RESET}"
            git stash pop 2>/dev/null || true
        fi
        exit 1
    fi

    normalize_permissions

    # Восстановление локальных изменений из stash при наличии
    if [ "$stashed" -eq 1 ]; then
        echo -e "  ${CYAN}🔄 Восстановление локальных изменений из stash...${RESET}"
        git stash pop 2>/dev/null || true
    fi

    NEW_HEAD=$(git rev-parse HEAD 2>/dev/null || true)

    if [ -n "$OLD_HEAD" ] && [ -n "$NEW_HEAD" ] && [ "$OLD_HEAD" != "$NEW_HEAD" ]; then
        echo -e "  ${GREEN}✔ Кодовая база успешно обновлена:${RESET} ${BOLD}${OLD_HEAD:0:7} → ${NEW_HEAD:0:7}${RESET}"
        display_changelog "$OLD_HEAD" "$NEW_HEAD" "$SHOW_DIFF"

        # Самообновление: если обновился сам update.sh, перезапускаем его
        if [ -z "${SENTINEL_RELOADED:-}" ]; then
            if git diff --name-only "$OLD_HEAD" "$NEW_HEAD" 2>/dev/null | grep -q "update.sh"; then
                echo -e "  ${CYAN}🔄 Скрипт update.sh был обновлен. Перезапуск обновленного скрипта...${RESET}\n"
                export SENTINEL_RELOADED=1
                exec bash "$0" "${SCRIPT_ARGS[@]}"
            fi
        fi
    else
        echo -e "  ${GREEN}✔ Кодовая база уже актуальна (Up to date).${RESET}"
        display_changelog "$OLD_HEAD" "$NEW_HEAD" "$SHOW_DIFF"
    fi
}

build_and_restart_containers() {
    get_compose_cmd
    if [ -z "$COMPOSE_CMD" ]; then
        echo -e "  ${YELLOW}⚠️ Docker Compose не найден. Код обновлен, перезапустите контейнеры вручную.${RESET}"
        return 0
    fi

    # 1. Zero-Downtime пересборка: сервис продолжает отвечать клиентам во время сборки
    echo -e ">> [2/4] 🔨 Сборка обновленного Docker-образа (сервис продолжает работать)..."
    if ! $COMPOSE_CMD build music-server; then
        echo -e "  ${RED}❌ Ошибка: сбой сборки Docker-образа!${RESET}"
        echo -e "  ${YELLOW}⚠️ Предыдущая версия контейнера продолжает работать без сбоев.${RESET}"
        return 1
    fi
    echo -e "  ${GREEN}✔ Docker-образ успешно собран без простоя сервиса.${RESET}"

    # 2. Быстрый перезапуск (~1-2 сек) только после успешного завершения сборки
    echo -e ">> [3/4] 🔄 Быстрый перезапуск контейнеров с новым образом..."
    if ! $COMPOSE_CMD up -d --no-build; then
        echo -e "  ${RED}❌ Ошибка запуска контейнеров через Docker Compose!${RESET}"
        return 1
    fi

    # 3. Верификация запуска контейнера
    echo -e ">> [4/4] 🏥 Проверка состояния сервиса..."
    sleep 3
    local container_status
    container_status=$(docker inspect --format='{{.State.Status}}' music-server 2>/dev/null || true)
    if [ "$container_status" = "running" ]; then
        echo -e "  ${GREEN}✅ Сервис music-server успешно запущен и работает!${RESET}"
    else
        echo -e "  ${RED}❌ Внимание: контейнер music-server имеет статус '${container_status:-не найден}'!${RESET}"
        echo "  📊 Последние логи аварийного завершения:"
        $COMPOSE_CMD logs --tail=40 music-server 2>/dev/null || true
        return 1
    fi

    # 4. Очистка неиспользуемых висячих слоев сборщика и образов
    echo -e "🧹 Очистка неиспользуемых слоев и висячих образов Docker..."
    docker image prune -f 2>/dev/null || true
    docker builder prune -f 2>/dev/null || true

    echo -e "\n>> 📊 Текущий статус контейнеров:"
    $COMPOSE_CMD ps
    return 0
}

normalize_permissions() {
    local host_uid host_gid
    host_uid="${SUDO_UID:-$(id -u)}"
    host_gid="${SUDO_GID:-$(id -g)}"
    if [ -z "$host_gid" ] || [ "$host_gid" = "0" ]; then
        host_gid="1000"
    fi

    local data_uid=""
    if [ -d "data" ]; then
        data_uid=$(stat -c '%u' data 2>/dev/null || true)
    fi

    local needs_priv=0
    if [ -d "data" ]; then
        if [ "$data_uid" != "1000" ] || [ ! -w "data" ] || [ ! -x "data" ] || { [ -e "data/.gitkeep" ] && [ ! -w "data/.gitkeep" ]; }; then
            needs_priv=1
        fi
    fi

    local can_priv=0
    local use_sudo=""
    if [ "$(id -u)" -eq 0 ]; then
        can_priv=1
    elif command -v sudo >/dev/null 2>&1; then
        if sudo -n true 2>/dev/null; then
            can_priv=1
            use_sudo="sudo -n"
        elif [ "$needs_priv" -eq 1 ] && [ -t 0 ]; then
            if sudo true; then
                can_priv=1
                use_sudo="sudo"
            fi
        fi
    fi

    _priv_exec() {
        if [ -n "$use_sudo" ]; then
            $use_sudo "$@"
        else
            "$@"
        fi
    }

    if [ -d "data" ]; then
        if [ "$can_priv" -eq 1 ]; then
            _priv_exec chown -R "1000:${host_gid}" data 2>/dev/null || true
            _priv_exec chmod -R u+rwX,g+rwX,o-rwx data 2>/dev/null || true
            _priv_exec find data -type d -exec chmod g+s {} + 2>/dev/null || true
        elif [ -w "data" ] && [ "$data_uid" = "1000" ]; then
            chmod -R u+rwX,g+rwX,o-rwx data 2>/dev/null || true
        fi
        local secret_file
        for secret_file in data/.secret_key data/key.pem; do
            if [ -e "$secret_file" ]; then
                if [ "$can_priv" -eq 1 ]; then
                    _priv_exec chmod 600 "$secret_file" 2>/dev/null || true
                elif [ -O "$secret_file" ]; then
                    chmod 600 "$secret_file" 2>/dev/null || true
                fi
            fi
        done
    fi

    if [ -d "plugins" ]; then
        if [ "$can_priv" -eq 1 ]; then
            _priv_exec chown -R "${host_uid}:${host_gid}" plugins 2>/dev/null || true
            _priv_exec chmod -R u+rwX,go+rX,go-w plugins 2>/dev/null || true
        elif [ -w "plugins" ]; then
            chmod -R u+rwX,go+rX,go-w plugins 2>/dev/null || true
        fi
    fi
}

# Режим фонового демона для 1-Click Update из веб-интерфейса
if [ "$WATCH_MODE" -eq 1 ]; then
    echo -e "=========================================="
    echo -e " ${BOLD}👀 Режим фонового отслеживания 1-Click Update${RESET}"
    echo -e "=========================================="
    echo " Ожидание триггера обновления из веб-интерфейса (data/update.trigger)..."
    TRIGGER_FILE="data/update.trigger"
    while true; do
        if [ -f "$TRIGGER_FILE" ] || [ "${SENTINEL_UPDATE_PENDING:-0}" -eq 1 ]; then
            echo ""
            if [ -f "$TRIGGER_FILE" ]; then
                echo -e "⚡ [$(date '+%Y-%m-%d %H:%M:%S')] ${CYAN}Обнаружен триггер обновления из веб-интерфейса!${RESET}"
                rm -f "$TRIGGER_FILE"
                export SENTINEL_UPDATE_PENDING=1
                pull_updates "main"
            else
                echo -e "⚡ [$(date '+%Y-%m-%d %H:%M:%S')] ${CYAN}Продолжаем отложенную сборку после самообновления update.sh...${RESET}"
            fi
            export SENTINEL_UPDATE_PENDING=0
            if command -v docker &> /dev/null; then
                get_compose_cmd
                echo "🔨 Сборка обновленного образа (сервер продолжает работать)..."
                if $COMPOSE_CMD build music-server; then
                    echo "🔄 Быстрый перезапуск контейнера..."
                    $COMPOSE_CMD up -d --no-build
                    echo "🧹 Очистка кэша сборки Docker..."
                    docker image prune -f 2>/dev/null || true
                    docker builder prune -f 2>/dev/null || true
                    echo -e "  ${GREEN}✅ Контейнер успешно обновлен и перезапущен!${RESET}"
                else
                    echo -e "  ${RED}❌ Ошибка сборки Docker-образа. Предыдущий контейнер продолжает работу.${RESET}"
                fi
            fi
            echo "👀 Возврат в режим отслеживания..."
        fi
        sleep 3
    done
    exit 0
fi

# Нормализация прав на тома данных: владелец UID 1000 (контейнер appuser), группа хоста (для git/update.sh)
normalize_permissions

# Скачивание и применение изменений из репозитория
pull_updates "main"

# Повторная нормализация прав на тома после обновления файлов
normalize_permissions

# Бесшовная пересборка и запуск контейнеров
if command -v docker &> /dev/null; then
    build_and_restart_containers

    echo "=========================================="
    echo -e " ${GREEN}✅ Sentinel Music Server успешно запущен!${RESET}"
    if [ "$NO_LOGS" -eq 1 ]; then
        echo " 📊 Логи контейнера:"
        $COMPOSE_CMD logs --tail=20 music-server
    elif [ -t 1 ]; then
        echo -e " 📡 Потоковый вывод логов в реальном времени (Ctrl+C для выхода):"
        echo "=========================================="
        $COMPOSE_CMD logs -f --tail=30 music-server
    else
        echo " 📊 Последние логи сервиса:"
        echo "=========================================="
        $COMPOSE_CMD logs --tail=30 music-server
    fi
else
    echo -e "  ${YELLOW}⚠️ Docker не найден. Файлы репозитория обновлены.${RESET}"
fi
