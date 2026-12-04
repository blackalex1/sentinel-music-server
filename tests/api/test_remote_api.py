import pytest
from api.remote import remote_manager, ConnectedDevice


def test_remote_manager_devices_tracking():
    """Тестирует внутреннюю логику менеджера устройств Sentinel Connect."""
    user_id = 9999
    dev1 = ConnectedDevice(
        websocket=None,
        device_id="dev_pc_1",
        name="Windows PC",
        device_type="player",
        user_id=user_id
    )
    remote_manager.register_device(dev1)

    devices = remote_manager.get_user_devices(user_id)
    assert len(devices) == 1
    assert devices[0]["id"] == "dev_pc_1"
    assert devices[0]["name"] == "Windows PC"
    assert devices[0]["can_play"] is True
    assert devices[0]["is_playing"] is False

    # Обновление состояния
    dev1.apply_state_update({"is_playing": True, "position_ms": 15000})
    devices2 = remote_manager.get_user_devices(user_id)
    assert devices2[0]["is_playing"] is True
    assert devices2[0]["position_ms"] == 15000

    # Очистка
    remote_manager.clear_user_data(user_id)


def test_remote_status_endpoint(client, auth_headers):
    """Проверка REST-эндпоинта статуса подключений /api/remote/status."""
    res = client.get("/api/remote/status", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert "has_pc" in data
    assert "is_pc_online" in data
    assert "online_devices" in data
    assert "last_playback_session" in data


def test_remote_status_with_device_id_filtering(client, auth_user_and_token):
    """Проверка, что передача device_id исключает текущий телефон из pc_device."""
    user, token = auth_user_and_token
    # Добавляем телефон как подключенное hybrid-устройство
    phone = ConnectedDevice(
        websocket=None,
        device_id="phone_abc_123",
        name="Android Phone",
        device_type="hybrid",
        user_id=user.id
    )
    remote_manager.register_device(phone)

    try:
        # Запрос с указанием своего device_id
        res = client.get(
            "/api/remote/status?device_id=phone_abc_123",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert res.status_code == 200
        data = res.json()
        # Телефон не должен считаться онлайн-ПК
        if data["pc_device"]:
            assert data["pc_device"]["id"] != "phone_abc_123"
    finally:
        remote_manager.clear_user_data(user.id)


def test_remote_devices_endpoint(client, auth_headers):
    """Проверка REST-эндпоинта списка устройств /api/remote/devices."""
    res = client.get("/api/remote/devices", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert "devices" in data
    assert isinstance(data["devices"], list)


def test_remote_command_routing_and_cross_user_defense(client, db_session):
    """Проверка безопасности отправки команд: запрет отправки команд устройствам других пользователей."""
    from database.models import User, SessionToken
    from core.security import hash_password, generate_session_token

    salt1, h1 = hash_password("Pass1")
    u1 = User(username="remote_u1", password_hash=h1, salt=salt1, is_admin=False)
    salt2, h2 = hash_password("Pass2")
    u2 = User(username="remote_u2", password_hash=h2, salt=salt2, is_admin=False)
    db_session.add_all([u1, u2])
    db_session.commit()

    t1 = generate_session_token()
    t2 = generate_session_token()
    db_session.add_all([
        SessionToken(token=t1, user_id=u1.id, device_name="D1"),
        SessionToken(token=t2, user_id=u2.id, device_name="D2")
    ])
    db_session.commit()

    # Регистрируем устройство для u2
    dev2 = ConnectedDevice(
        websocket=None,
        device_id="dev_victim_pc",
        name="User 2 PC",
        device_type="player",
        user_id=u2.id
    )
    remote_manager.register_device(dev2)

    # Попытка пользователя u1 отправить команду устройству пользователя u2
    res = client.post(
        "/api/remote/command",
        json={"target_device_id": "dev_victim_pc", "command": "PAUSE"},
        headers={"Authorization": f"Bearer {t1}"}
    )
    # Должен вернуть 404 (Устройство не найдено в сети текущего пользователя)
    assert res.status_code == 404

    # Очистка
    remote_manager.clear_user_data(u2.id)


def test_remote_playback_session_handoff(client, db_session):
    """Проверка сохранения и отдачи последней сессии воспроизведения (Handoff с телефона/ПК)."""
    from database.models import User, SessionToken
    from core.security import hash_password, generate_session_token

    salt, h = hash_password("PassHandoff")
    u = User(username="handoff_user", password_hash=h, salt=salt, is_admin=False)
    db_session.add(u)
    db_session.commit()

    tok = generate_session_token()
    db_session.add(SessionToken(token=tok, user_id=u.id, device_name="Phone"))
    db_session.commit()

    # Имитируем сохранение сессии сервером
    remote_manager.set_last_playback_session(u.id, {
        "current_track": {"id": 101, "title": "Handoff Track", "artist": "Handoff Artist"},
        "position_ms": 42000,
        "duration_ms": 180000,
        "queue": [],
        "device_name": "Смартфон",
        "saved_at": 1729000000.0
    })

    res = client.get("/api/remote/status", headers={"Authorization": f"Bearer {tok}"})
    assert res.status_code == 200
    session = res.json().get("last_playback_session")
    assert session is not None
    assert session["current_track"]["id"] == 101
    assert session["position_ms"] == 42000
    assert session["device_name"] == "Смартфон"

    # Очистка
    remote_manager.clear_user_data(u.id)


def test_remote_websocket_lifecycle(client, auth_user_and_token):
    """Тестирует полный жизненный цикл WebSocket-соединения Sentinel Connect через одноразовый тикет."""
    from starlette.websockets import WebSocketDisconnect

    user, token = auth_user_and_token
    device_id = "test_pc_ws_1"

    ticket_res = client.post("/api/remote/ws-ticket", headers={"Authorization": f"Bearer {token}"})
    assert ticket_res.status_code == 200
    ws_ticket = ticket_res.json()["ticket"]

    with client.websocket_connect(
        f"/api/remote/ws?ticket={ws_ticket}&device_id={device_id}&device_name=MyDesktop&device_type=player"
    ) as ws:
        # 1. Приветственное сообщение
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome"
        assert welcome["device_id"] == device_id
        assert any(d["id"] == device_id for d in welcome["devices"])

        # 2. Пинг / Понг
        ws.send_json({"action": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong"
        assert "time" in pong

        # 3. Запрос актуального списка устройств
        ws.send_json({"action": "request_devices"})
        devs_msg = ws.receive_json()
        assert devs_msg["type"] == "devices_update"
        assert len(devs_msg["devices"]) >= 1

        # 4. Обновление состояния воспроизведения
        ws.send_json({
            "action": "state_update",
            "state": {
                "is_playing": True,
                "position_ms": 12345,
                "duration_ms": 200000,
                "current_track": {"id": 10, "title": "Online Track", "artist": "Online Artist"}
            }
        })
        # Синхронизирующий пинг для гарантии обработки очереди событий сервера
        ws.send_json({"action": "ping"})
        ws.receive_json()

        # Проверяем, что менеджер обновил внутреннее состояние
        devs = remote_manager.get_user_devices(user.id)
        current_dev = next(d for d in devs if d["id"] == device_id)
        assert current_dev["is_playing"] is True
        assert current_dev["position_ms"] == 12345

        # Проверяем, что сессия Handoff зафиксировалась
        session = remote_manager.get_last_playback_session(user.id)
        assert session is not None
        assert session["current_track"]["id"] == 10

    # 5. После закрытия сокета устройство должно удалиться из активных
    devs_after = remote_manager.get_user_devices(user.id)
    assert not any(d["id"] == device_id for d in devs_after)

    # 6. Повторное использование того же одноразового WS-тикета должно отклоняться с кодом 1008
    with client.websocket_connect(
        f"/api/remote/ws?ticket={ws_ticket}&device_id={device_id}"
    ) as ws_reuse:
        err = ws_reuse.receive_json()
        assert err["type"] == "error"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws_reuse.receive_json()
        assert exc.value.code == 1008


def test_remote_websocket_command_routing_between_clients(client, auth_user_and_token):
    """Тестирует доставку команд между двумя клиентами одного аккаунта через WebSocket (Bearer header)."""
    user, token = auth_user_and_token
    dev_pc_id = "ws_player_pc"
    dev_phone_id = "ws_remote_phone"
    ws_headers = {"Authorization": f"Bearer {token}"}

    with client.websocket_connect(
        f"/api/remote/ws?device_id={dev_pc_id}&device_name=LivingRoomPC&device_type=player",
        headers=ws_headers,
    ) as ws_pc:
        # PC получает welcome
        ws_pc.receive_json()

        with client.websocket_connect(
            f"/api/remote/ws?device_id={dev_phone_id}&device_name=MyPhone&device_type=remote",
            headers=ws_headers,
        ) as ws_phone:
            # Phone получает welcome
            ws_phone.receive_json()
            # PC получает devices_update о подключении телефона
            update_on_pc = ws_pc.receive_json()
            assert update_on_pc["type"] == "devices_update"

            # Телефон шлет команду на ПК
            ws_phone.send_json({
                "action": "command",
                "target_device_id": dev_pc_id,
                "command": "PLAY_TRACK",
                "payload": {"track_id": 777}
            })

            # ПК должен получить команду
            cmd_received = ws_pc.receive_json()
            assert cmd_received["type"] == "command"
            assert cmd_received["from_device_id"] == dev_phone_id
            assert cmd_received["command"] == "PLAY_TRACK"
            assert cmd_received["payload"]["track_id"] == 777


def test_remote_websocket_auth_rejection(client):
    """Проверяет отклонение подключения с недействительным токеном с кодом 1008."""
    from starlette.websockets import WebSocketDisconnect

    with client.websocket_connect(
        "/api/remote/ws?ticket=non_existent_fake_ticket&device_id=fake_dev"
    ) as ws:
        err = ws.receive_json()
        assert err["type"] == "error"
        assert "токен" in err["message"].lower()
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1008


def test_remote_party_mode_lifecycle_and_sync(client, auth_user_and_token):
    """Тестирует создание, присоединение, широковещательную синхронизацию таймкода и выход из Party Mode."""
    user, token = auth_user_and_token
    auth_headers = {"Authorization": f"Bearer {token}"}

    # 1. Проверяем статус когда пати еще нет
    res = client.get("/api/remote/party", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["active"] is False

    dev_host_id = "party_host_pc"
    dev_guest_id = "party_guest_phone"

    with client.websocket_connect(
        f"/api/remote/ws?device_id={dev_host_id}&device_name=HostPC&device_type=player",
        headers=auth_headers,
    ) as ws_host:
        ws_host.receive_json()  # welcome

        with client.websocket_connect(
            f"/api/remote/ws?device_id={dev_guest_id}&device_name=GuestPhone&device_type=player",
            headers=auth_headers,
        ) as ws_guest:
            ws_guest.receive_json()  # welcome
            ws_host.receive_json()   # devices_update

            # Хост создает Party Mode
            ws_host.send_json({
                "action": "party_create",
                "name": "Friday Vibe Session"
            })
            party_created = ws_host.receive_json()
            assert party_created["type"] == "party_created"
            assert party_created["party"]["host_device_id"] == dev_host_id
            assert "anchor_server_time" in party_created["party"]

            # Гость получает party_update о создании комнаты
            update_on_guest = ws_guest.receive_json()
            assert update_on_guest["type"] == "party_update"

            # Гость присоединяется к сессии
            ws_guest.send_json({
                "action": "party_join"
            })
            guest_joined = ws_guest.receive_json()
            assert guest_joined["type"] == "party_joined"
            assert guest_joined["party"]["host_device_id"] == dev_host_id

            # Хост начинает воспроизведение трека
            ws_host.send_json({
                "action": "state_update",
                "state": {
                    "is_playing": True,
                    "position_ms": 45000,
                    "current_track": {"id": 99, "title": "Sync Anthem", "artist": "Master"}
                }
            })

            # Гость получает party_sync с точным таймкодом и состоянием воспроизведения,
            # а также стандартный device_state Sentinel Connect
            msgs = [ws_guest.receive_json(), ws_guest.receive_json()]
            sync_event = next(m for m in msgs if m["type"] == "party_sync")
            assert sync_event["party"]["is_playing"] is True
            assert sync_event["party"]["anchor_position_ms"] == 45000
            assert sync_event["party"]["current_track"]["title"] == "Sync Anthem"
            assert sync_event["party"]["anchor_server_time"] > 0

            # Проверяем REST API отображения Party Mode
            rest_status = client.get("/api/remote/party", headers=auth_headers).json()
            assert rest_status["active"] is True
            assert len(rest_status["party"]["members"]) == 2

            # Хост закрывает пати
            ws_host.send_json({"action": "party_leave"})
            ws_host.receive_json()  # party_left
            guest_closed = ws_guest.receive_json()
            assert guest_closed["type"] == "party_closed"

