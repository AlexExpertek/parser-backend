from app.services.email_template import render_email_html


def test_render_email_html_wraps_subject_body_and_attachments() -> None:
    html = render_email_html(
        subject="КП <тест>",
        body=(
            "<p><strong>Привет</strong> <a href='https://example.ru/'>ссылка</a></p>"
            "<ul><li>Пункт</li></ul><script>alert(1)</script>"
        ),
        attachments=[("presentation.pdf", 2048)],
    )

    assert "КП &lt;тест&gt;" in html
    assert "Ступинский Торговый Дом" in html
    assert "Официальное письмо" in html
    assert "font-weight:bold" in html
    assert 'href="https://example.ru/"' in html
    assert 'target="_blank"' in html
    assert "<script" not in html
    assert "alert(1)" not in html
    assert "Вложения" in html
    assert "presentation.pdf" in html
    assert "2 КБ" in html
    assert html.startswith('<table role="presentation"')
    assert "max-width:640px" in html
    assert html.endswith("<!--")
    assert "#142632" in html
    assert "#007b95" in html
    assert "#f2f5f6" in html
    assert "Письмо от компании «Ступинский Торговый Дом»" in html


def test_render_email_html_escapes_plain_text() -> None:
    html = render_email_html(
        subject="Тема",
        body="Строка 1 & 2\nСтрока 2",
        attachments=[],
    )

    assert "Строка 1 &amp; 2" in html
    assert "<br" in html
    assert "Вложения" not in html
    assert "Ступинский Торговый Дом" in html


def test_render_email_html_without_body_keeps_subject() -> None:
    html = render_email_html(subject="Только тема", body=None, attachments=None)

    assert "Только тема" in html
    assert "Ступинский Торговый Дом" in html


def test_render_email_html_styles_images() -> None:
    html = render_email_html(
        subject="Фото",
        body='<p>Текст</p><img src="https://example.ru/photo.png" alt="Фото">',
        attachments=[],
    )

    assert '<img' in html
    assert 'src="https://example.ru/photo.png"' in html
    assert 'alt="Фото"' in html
    assert "max-width:100%;height:auto" in html
