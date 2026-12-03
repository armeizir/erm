"""Data-only installer; run using install.sh from the Django project root."""
import json
import os
from datetime import date
from pathlib import Path
from django.db import transaction, router
from django.db.models import Q
from awareness.models import AwarenessCampaign, AwarenessQuestion, AwarenessAttempt


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run():
    mode = os.environ['AWARENESS_MODE']
    data = json.loads((Path(os.environ['AWARENESS_PACKAGE_DIR']) / 'campaign.json').read_text(encoding='utf-8'))
    c = data['campaign']
    qs = data['questions']
    for field in ('start_date', 'end_date'):
        c[field] = date.fromisoformat(c[field])
    require(c['start_date'] == date(2026,12,3) and c['end_date'] == date(2026,12,31), 'Periode tidak sesuai paket.')
    require(c['passing_score']==70 and c['max_attempts']==2, 'Konfigurasi nilai/percobaan tidak sesuai.')
    require(len(qs)==15 and [q['order'] for q in qs]==list(range(1,16)), 'Jumlah/urutan soal tidak valid.')
    for q in qs:
        opts=[q['option_'+a] for a in 'abcd']
        require(q['correct_answer'] in ('A','B','C','D') and q['weight']==1 and q['is_active'] is True, f"Soal {q['order']} tidak valid")
        require(len(set(opts))==4 and all(x.strip() and len(x)<=500 for x in opts), f"Pilihan soal {q['order']} tidak valid")
    for model, values in ((AwarenessCampaign,c),(AwarenessQuestion,qs[0])):
        fields={f.name for f in model._meta.concrete_fields}
        require(set(values)<=fields, f'Skema {model.__name__} tidak kompatibel: {set(values)-fields}')
    db=router.db_for_write(AwarenessCampaign)
    require(router.db_for_write(AwarenessQuestion)==db and router.db_for_write(AwarenessAttempt)==db, 'Router database berbeda; hentikan instalasi.')
    print(f'Database alias: {db}; mode: {mode}')
    campaigns=AwarenessCampaign.objects.using(db)
    questions=AwarenessQuestion.objects.using(db)
    attempts=AwarenessAttempt.objects.using(db)
    # No modifications to existing campaigns, including previous semester.
    def find(lock=False):
        query=campaigns.filter(title__iexact=c['title'])
        if lock: query=query.select_for_update()
        found=list(query[:2])
        require(len(found)<=1, 'Judul campaign duplikat; periksa admin secara manual.')
        return found[0] if found else None

    def validate_existing(obj, allow_inactive=False):
        diff=[k for k,v in c.items() if getattr(obj,k)!=v and not (allow_inactive and k=='is_active')]
        require(not diff, f'Campaign sudah ada tetapi berbeda pada {diff}; tidak ditimpa.')
        existing=list(questions.filter(campaign_id=obj.pk).order_by('order','pk'))
        require(len(existing)==15, 'Campaign sudah ada dengan jumlah soal berbeda; tidak ditimpa.')
        for row, expected in zip(existing,qs):
            require(all(getattr(row,k)==v for k,v in expected.items()), f'Soal {expected["order"]} berbeda; tidak ditimpa.')
        return obj

    def report(obj):
        print(f'Campaign ID={obj.pk} | {obj.title}')
        print(f'Periode={obj.start_date} s.d. {obj.end_date} | aktif={obj.is_active} | aktif saat ini={obj.is_currently_active()}')
        print(f'Soal aktif={questions.filter(campaign_id=obj.pk,is_active=True).count()} | passing score={obj.passing_score} | max attempts={obj.max_attempts}')
        print(f'Percobaan tersimpan={attempts.filter(campaign_id=obj.pk).count()}')

    if mode=='--check':
        obj=find()
        if obj:
            report(validate_existing(obj, allow_inactive=True))
            print('CHECK OK: campaign sudah ada; tidak ada perubahan.')
        else:
            draft=AwarenessCampaign(**c)
            draft.full_clean()
            for q in qs:
                AwarenessQuestion(**q).full_clean(exclude=['campaign'])
            print('CHECK OK: 15 soal valid terhadap model; belum ada campaign dengan judul tersebut. Tidak ada penulisan database.')
        return
    if mode=='--verify':
        obj=find()
        require(obj is not None, 'Campaign belum terpasang.')
        report(validate_existing(obj, allow_inactive=True))
        print('VERIFY OK: konfigurasi dan 15 soal cocok dengan paket (status aktif dilaporkan terpisah).')
        return
    with transaction.atomic(using=db):
        obj=find(lock=True)
        if mode=='--deactivate':
            require(obj is not None,'Campaign belum terpasang.')
            validate_existing(obj, allow_inactive=True)
            if obj.is_active:
                obj.is_active=False
                obj.save(using=db,update_fields=['is_active','updated_at'])
            report(obj)
            print('DEACTIVATE OK: campaign dinonaktifkan; soal dan histori tetap disimpan.')
            return
        require(mode=='--apply','Mode tidak dikenal.')
        if obj:
            report(validate_existing(obj))
            print('NO-OP: campaign identik sudah terpasang. Tidak membuat duplikat.')
            return
        obj=AwarenessCampaign(**c)
        obj.full_clean()
        obj.save(using=db,force_insert=True)
        for q in qs:
            row=AwarenessQuestion(campaign=obj,**q)
            row.full_clean()
            row.save(using=db,force_insert=True)
        validate_existing(obj)
        report(obj)
    print('APPLY OK: campaign dan 15 soal tersimpan dalam satu transaksi.')

if __name__=='__main__':
    run()
