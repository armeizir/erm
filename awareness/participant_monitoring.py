from collections import defaultdict
from django.shortcuts import render
from .models import AwarenessAttempt
from .notifications import eligible_awareness_users


def can_monitor(user):
    return (
        user.is_authenticated
        and user.is_active
        and (
            user.is_superuser
            or user.has_perm("awareness.view_awarenessattempt")
            or (
                user.is_staff
                and user.groups.filter(name="BID MRK").exists()
            )
        )
    )


def monitor(request, campaign, display_name, group_label):
    from .views import _template_context

    users = {
        u.pk:u
        for u in eligible_awareness_users()
        .prefetch_related("groups")
    }

    target_ids=set(users)
    attempts=defaultdict(list)

    for a in campaign.attempts.all().select_related("user").prefetch_related("user__groups"):
        attempts[a.user_id].append(a)
        if a.status in (
            AwarenessAttempt.STATUS_SUBMITTED,
            AwarenessAttempt.STATUS_PASSED,
            AwarenessAttempt.STATUS_FAILED,
            AwarenessAttempt.STATUS_EXPIRED,
        ):
            users.setdefault(a.user_id,a.user)

    rows = []
    groups = defaultdict(
        lambda: dict(total=0,done=0,pending=0)
    )

    counts = dict(
        done=0,not_started=0,unfinished=0
    )

    completed = {
        AwarenessAttempt.STATUS_SUBMITTED,
        AwarenessAttempt.STATUS_PASSED,
        AwarenessAttempt.STATUS_FAILED,
    }

    for pk,u in users.items():
        history=attempts[pk]
        states={a.status for a in history}

        if states & completed:
            status="done"
            label="Sudah mengisi"
            if pk in target_ids: counts["done"]+=1

        elif not history:
            status="not_started"
            label="Belum mengisi"
            if pk in target_ids: counts["not_started"]+=1

        else:
            status="unfinished"
            label=(
                "Kedaluwarsa / belum selesai"
                if AwarenessAttempt.STATUS_EXPIRED in states
                else "Sudah memulai / belum selesai"
            )
            if pk in target_ids: counts["unfinished"]+=1

        group=group_label(u)

        if pk in target_ids:
            groups[group]["total"]+=1
            if status=="done":
                groups[group]["done"]+=1
            else:
                groups[group]["pending"]+=1

        rows.append(dict(
            name=display_name(u),
            group=group,
            status=status,
            label=label,in_target=pk in target_ids,
        ))

    total=len(target_ids)
    pending=counts["not_started"]+counts["unfinished"]

    assert counts["done"]+pending==total

    percentage=round(
        counts["done"]*100/total,2
    ) if total else None

    selected=request.GET.get("status","all")
    q=request.GET.get("q","").strip()[:100]
    group=request.GET.get("group","")

    if selected=="pending":
        rows=[r for r in rows if r["in_target"] and r["status"]!="done"]
    elif selected in ("done","not_started","unfinished"):
        rows=[r for r in rows if r["status"]==selected and (selected=="done" or r["in_target"])]
    else:
        selected="all"

    if q:
        rows=[
            r for r in rows
            if q.casefold() in r["name"].casefold()
        ]

    if group:
        rows=[r for r in rows if r["group"]==group]

    rows.sort(key=lambda r:(
        r["group"].casefold(),r["name"].casefold()
    ))

    group_rows=[
        {
            "group":name,
            **g,
            "percentage":round(
                g["done"]*100/g["total"],2
            ),
        }
        for name,g in sorted(
            groups.items(),
            key=lambda item:item[0].casefold()
        )
    ]

    return render(
        request,
        "awareness/participants_monitoring.html",
        _template_context(
            campaign=campaign,
            rows=rows,
            total=total,
            pending=pending,
            percentage=percentage,
            counts=counts,
            group_rows=group_rows,
            selected=selected,
            selected_group=group,
            query=q,
        )
    )
