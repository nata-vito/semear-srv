from httpx import AsyncClient


async def test_full_phase1_church_onboarding_and_admin_ticket_flow(client: AsyncClient) -> None:
    domain = "financeiro.igrejavida.org.br"

    # 1. Register a white-label church with custom domain and initial admin
    reg_resp = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Vida Nova",
            "slug": "igreja-vida-nova",
            "custom_domain": domain,
            "city": "São Paulo",
            "state": "SP",
            "primary_color": "#047857",
            "secondary_color": "#064E3B",
            "accent_color": "#F59E0B",
            "initial_admin_name": "Pastor Carlos",
            "initial_admin_email": "carlos@igrejavida.org.br",
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    church = reg_resp.json()
    assert church["custom_domain"] == domain
    assert church["theme"]["primary_color"] == "#047857"

    # 2. White-label config resolves by custom domain
    cfg_resp = await client.get(
        "/api/v1/tenants/public/config",
        headers={"X-Tenant-Domain": domain},
    )
    assert cfg_resp.status_code == 200
    cfg = cfg_resp.json()
    assert cfg["is_platform_default"] is False
    assert cfg["name"] == "Igreja Vida Nova"
    assert cfg["theme"]["primary_color"] == "#047857"

    # 3. Initial admin signs in -> already CHURCH_ADMIN and onboarded
    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "carlos@igrejavida.org.br", "full_name": "Pastor Carlos"},
    )
    assert admin_login.status_code == 200
    admin_token = admin_login.json()["access_token"]
    assert admin_login.json()["session"]["role"] == "CHURCH_ADMIN"
    assert admin_login.json()["session"]["is_first_access"] is False

    # 4. Regular member signs in -> first access -> completes onboarding as MEMBER only
    member_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "maria@gmail.com", "full_name": "Maria Silva"},
    )
    assert member_login.status_code == 200
    member_token = member_login.json()["access_token"]
    assert member_login.json()["session"]["is_first_access"] is True

    member_onboard = await client.post(
        "/api/v1/auth/onboarding",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {member_token}",
        },
        json={
            "full_name": "Maria Silva",
            "phone": "11988887777",
            "congregation": "Sede",
            "request_admin_access": False,
        },
    )
    assert member_onboard.status_code == 200
    member_session = member_onboard.json()
    assert member_session["onboarding_completed"] is True
    assert member_session["role"] == "MEMBER"
    assert member_session["phone"] == "+5511988887777"
    assert member_session["pending_admin_ticket"] is None

    # Regular member cannot access admin tickets panel
    forbidden_resp = await client.get(
        "/api/v1/tickets",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {member_token}",
        },
    )
    assert forbidden_resp.status_code == 403

    # 5. Treasurer candidate signs in -> requests ADM access during onboarding
    treasurer_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "joao.tesoureiro@gmail.com", "full_name": "João Souza"},
    )
    treasurer_token = treasurer_login.json()["access_token"]
    assert treasurer_login.json()["session"]["is_first_access"] is True

    treasurer_onboard = await client.post(
        "/api/v1/auth/onboarding",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {treasurer_token}",
        },
        json={
            "full_name": "João Souza",
            "phone": "11977776666",
            "congregation": "Sede",
            "request_admin_access": True,
            "admin_justification": "Sou o novo tesoureiro eleito em assembleia.",
        },
    )
    assert treasurer_onboard.status_code == 200
    t_session = treasurer_onboard.json()
    assert t_session["role"] == "MEMBER"  # Still member until approved
    assert t_session["pending_admin_ticket"]["status"] == "PENDING"
    ticket_id = t_session["pending_admin_ticket"]["ticket_id"]

    # 6. Admin lists pending tickets and approves João
    tickets_resp = await client.get(
        "/api/v1/tickets?status=PENDING",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {admin_token}",
        },
    )
    assert tickets_resp.status_code == 200
    tickets = tickets_resp.json()
    assert len(tickets) == 1
    assert tickets[0]["ticket_id"] == ticket_id
    assert tickets[0]["requester_email"] == "joao.tesoureiro@gmail.com"

    approve_resp = await client.post(
        f"/api/v1/tickets/{ticket_id}/review",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {admin_token}",
        },
        json={"decision": "APPROVED", "review_notes": "Aprovado pela diretoria."},
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["status"] == "APPROVED"

    # 7. João checks /auth/me -> now promoted to CHURCH_ADMIN!
    joao_me = await client.get(
        "/api/v1/auth/me",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {treasurer_token}",
        },
    )
    assert joao_me.status_code == 200
    assert joao_me.json()["role"] == "CHURCH_ADMIN"
    assert joao_me.json()["pending_admin_ticket"] is None


async def test_multi_tenant_ticket_isolation(client: AsyncClient) -> None:
    # Register two separate churches
    r1 = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Alfa",
            "slug": "igreja-alfa",
            "custom_domain": "alfa.igreja.org.br",
            "initial_admin_name": "Admin Alfa",
            "initial_admin_email": "admin@alfa.org.br",
        },
    )
    assert r1.status_code == 201, r1.text
    r2 = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Beta",
            "slug": "igreja-beta",
            "custom_domain": "beta.igreja.org.br",
            "initial_admin_name": "Admin Beta",
            "initial_admin_email": "admin@beta.org.br",
        },
    )
    assert r2.status_code == 201, r2.text

    # User creates a pending ticket in Igreja Alfa
    u_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": "alfa.igreja.org.br"},
        json={"email": "candidato@alfa.org.br", "full_name": "Candidato Alfa"},
    )
    assert u_login.status_code == 200, u_login.text
    u_token = u_login.json()["access_token"]
    onboard = await client.post(
        "/api/v1/auth/onboarding",
        headers={
            "X-Tenant-Domain": "alfa.igreja.org.br",
            "Authorization": f"Bearer {u_token}",
        },
        json={
            "full_name": "Candidato Alfa",
            "phone": "11911112222",
            "request_admin_access": True,
        },
    )
    alfa_ticket_id = onboard.json()["pending_admin_ticket"]["ticket_id"]

    # Admin of Igreja Beta logs in and tries to list/review Igreja Alfa's ticket
    beta_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": "beta.igreja.org.br"},
        json={"email": "admin@beta.org.br", "full_name": "Admin Beta"},
    )
    assert beta_login.status_code == 200, beta_login.text
    beta_token = beta_login.json()["access_token"]

    beta_tickets = await client.get(
        "/api/v1/tickets",
        headers={
            "X-Tenant-Domain": "beta.igreja.org.br",
            "Authorization": f"Bearer {beta_token}",
        },
    )
    assert beta_tickets.status_code == 200
    assert beta_tickets.json() == []

    cross_review = await client.post(
        f"/api/v1/tickets/{alfa_ticket_id}/review",
        headers={
            "X-Tenant-Domain": "beta.igreja.org.br",
            "Authorization": f"Bearer {beta_token}",
        },
        json={"decision": "APPROVED"},
    )
    assert cross_review.status_code == 404


async def test_refresh_token_and_post_onboarding_ticket_resubmit(client: AsyncClient) -> None:
    domain = "financeiro.graca.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja da Graça",
            "slug": "igreja-da-graca",
            "custom_domain": domain,
            "initial_admin_name": "Pr. Marcos",
            "initial_admin_email": "marcos@graca.org.br",
        },
    )
    assert reg.status_code == 201

    # Member logs in (sets HttpOnly access + refresh cookies) and completes onboarding as MEMBER
    login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "ana@gmail.com", "full_name": "Ana Paula"},
    )
    assert login.status_code == 200
    ana_token = login.json()["access_token"]

    # Refresh session using refresh cookie
    refresh = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-Tenant-Domain": domain},
    )
    assert refresh.status_code == 200, refresh.text
    assert refresh.json()["session"]["email"] == "ana@gmail.com"

    # Member later requests ADM access via POST /api/v1/tickets
    req_ticket = await client.post(
        "/api/v1/tickets",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {ana_token}",
        },
        json={"justification": "Fui nomeada auxiliar da tesouraria."},
    )
    assert req_ticket.status_code == 201
    t1_id = req_ticket.json()["ticket_id"]

    # Duplicate pending ticket must be blocked (409)
    dup = await client.post(
        "/api/v1/tickets",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {ana_token}",
        },
        json={"justification": "Segunda tentativa enquanto pendente."},
    )
    assert dup.status_code == 409

    # Admin rejects the ticket with a reason
    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "marcos@graca.org.br", "full_name": "Pr. Marcos"},
    )
    admin_token = admin_login.json()["access_token"]

    reject = await client.post(
        f"/api/v1/tickets/{t1_id}/review",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {admin_token}",
        },
        json={"decision": "REJECTED", "review_notes": "Aguardando ata da diretoria."},
    )
    assert reject.status_code == 200

    # Member sees rejected ticket feedback in /auth/me
    me = await client.get(
        "/api/v1/auth/me",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {ana_token}",
        },
    )
    assert me.status_code == 200
    assert me.json()["pending_admin_ticket"] is None
    assert me.json()["latest_admin_ticket"]["status"] == "REJECTED"
    assert me.json()["latest_admin_ticket"]["review_notes"] == "Aguardando ata da diretoria."

    # Member can now submit a new ticket after rejection
    resubmit = await client.post(
        "/api/v1/tickets",
        headers={
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {ana_token}",
        },
        json={"justification": "Ata publicada, solicitando novamente."},
    )
    assert resubmit.status_code == 201
    assert resubmit.json()["status"] == "PENDING"
