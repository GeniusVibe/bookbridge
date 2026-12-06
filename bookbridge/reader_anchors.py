"""Configuration contract of the anchor-letters display mode; the mode itself lives in the reader addon."""
import re

ADDON='anchors'
# These scripts need no shaping across a word: a bold prefix cannot break a cursive join or a conjunct.
SCRIPTS={'Latin','Cyrillic','Greek','Armenian','Georgian'}
LIMITS=[('font_weight',500,900),('min_word_letters',1,8),('max_anchor_letters',1,16),('chunk_words',100,50000)]
LABELS={'toggle','hint','help'}


def validate(c):
    row=next((a for a in c['ui']['reader']['addons'] if isinstance(a,dict) and a.get('id')==ADDON),None)
    if row is None:raise ValueError('Проверьте дополнение опорных букв.')
    if row.get('engines')!=['epub']:raise ValueError('Опорные буквы работают только в движке EPUB.')
    if type(row.get('default_enabled')) is not bool:raise ValueError('Проверьте исходное состояние опорных букв.')
    if any(type(row.get(k)) is not int or not low<=row[k]<=high for k,low,high in LIMITS):raise ValueError('Проверьте пределы опорных букв.')
    if type(row.get('ratio')) not in (int,float) or not .1<=row['ratio']<=.5:raise ValueError('Проверьте долю опорных букв.')
    if not isinstance(row.get('class_name'),str) or not re.fullmatch('[a-z][a-z0-9-]{0,31}',row['class_name']):raise ValueError('Проверьте класс опорных букв.')
    if not isinstance(row.get('text_role'),str) or not re.fullmatch('[a-z]{1,16}',row['text_role']):raise ValueError('Проверьте роль текста опорных букв.')
    scripts=row.get('scripts')
    if not isinstance(scripts,list) or not scripts or any(s not in SCRIPTS for s in scripts) or len(set(scripts))!=len(scripts):raise ValueError('Проверьте письменности опорных букв.')
    joiners=row.get('word_joiners')
    if not isinstance(joiners,list) or len(joiners)>8 or any(not isinstance(j,str) or not re.fullmatch('[0-9a-f]{2,6}',j) for j in joiners):raise ValueError('Проверьте соединители слов.')
    tags=row.get('skip_tags')
    if not isinstance(tags,list) or not tags or len(tags)>64 or any(not isinstance(t,str) or not re.fullmatch('[a-z][a-z0-9]{0,15}',t) for t in tags):raise ValueError('Проверьте исключения опорных букв.')
    labels=row.get('labels')
    if not isinstance(labels,dict) or not LABELS<=set(labels) or any(not isinstance(labels[k],str) or not labels[k].strip() for k in LABELS):raise ValueError('Проверьте подписи опорных букв.')
