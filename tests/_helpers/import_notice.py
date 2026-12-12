"""Capture what the import notice card is asked to show (notice plan T4)."""


def capture_notices(monkeypatch, mw):
    notices = []
    monkeypatch.setattr(mw._import_notice, "show_notice",
                        lambda notice, badge, **kw: notices.append(notice))
    return notices


def notice_text(notice):
    parts = [notice.title, notice.summary]
    for group in notice.groups:
        parts += [group.heading, group.explanation, *group.examples]
    return "\n".join(parts)


def group_headings(notice):
    return [group.heading for group in notice.groups]
