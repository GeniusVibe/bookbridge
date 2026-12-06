"""Transparent translation checks. These are warnings, not semantic certification."""
import copy,json,re,time
from collections import Counter
from .settings import atomic_json,digest,config,fill_missing

def words(text):return re.findall(r'[^\W\d_]+',text.lower(),re.UNICODE)

def numbers(text):
    # Recognise equivalent 12/24-hour clock notation without normalising identifiers.
    def clock(match):
        hour=int(match[1])%12+(12 if match[3].lower()=='p' else 0)
        return f'{hour:02}:{match[2]}'
    text=re.sub(r'\b(1[0-2]|[1-9]):([0-5]\d)\s*([ap])\.?m\.?(?!\w)',clock,text,flags=re.I)
    text=re.sub(r'\b([01]?\d|2[0-3]):([0-5]\d)\b',lambda match:f'{int(match[1]):02}:{match[2]}',text)
    return Counter(re.findall(r'\d+',text))

def inspect_pair(source,translation,source_lang,target_lang,rules=None):
    rules=rules or config()['quality']['rules'];warnings=[]
    if not translation.strip():return ['empty_translation']
    if source_lang==target_lang:return warnings
    letters=sum(c.isalpha() for c in source)
    if letters>rules['unchanged_min_letters'] and source.strip().casefold()==translation.strip().casefold():warnings.append('unchanged_text')
    if numbers(source)!=numbers(translation):warnings.append('numbers_changed')
    if letters>rules['shortened_min_letters'] and len(translation)<len(source)*rules['shortened_ratio']:warnings.append('possibly_shortened')
    target=target_lang.split('-')[0].split('_')[0]
    scripts={'ru':r'[А-Яа-яЁё]','uk':r'[А-Яа-яІіЇїЄєҐґ]','en':r'[A-Za-z]','ar':r'[\u0600-\u06ff]','he':r'[\u0590-\u05ff]','ja':r'[\u3040-\u30ff\u4e00-\u9fff]','zh':r'[\u4e00-\u9fff]','ko':r'[\uac00-\ud7af]'}
    if letters>rules['unchanged_min_letters'] and target in scripts and not re.search(scripts[target],translation):warnings.append('target_script_missing')
    tokens=words(translation)
    if len(tokens)>rules['repeat_min_words'] and len(set(tokens))/len(tokens)<rules['repeat_unique_ratio']:warnings.append('possibly_repeated')
    return warnings

def review(doc,translations,c,directory,cancel_event,progress):
    from . import providers
    opts=fill_missing(c.get('quality',{}),config()['quality']);source=c['translation']['source'];target=c['translation']['target']
    result={'enabled':bool(opts.get('enabled')),'method':'heuristics','status':'complete','semantic_guarantee':False,'checked_segments':0,'back_translated_segments':0,'issues':[],'unavailable_reason':None}
    blocks=[b for b in doc['blocks'] if b.get('text') and any(ch.isalpha() for ch in b['text'])]
    reverse=copy.deepcopy(c);reverse['translation'].update(source=target,target=source)
    if opts.get('provider','same')!='same':reverse['translation']['provider']=opts['provider']
    p=providers.provider(reverse);result['reviewer']=p['id'];result['reviewer_model']=p.get('model','')
    cache_path=directory/'quality-cache.json';saved=json.loads(cache_path.read_text(encoding='utf-8')) if cache_path.exists() else {}
    limit=opts.get('max_segments',0);selected=blocks if not limit else blocks[:limit]
    back_enabled=bool(opts.get('enabled')) and source!=target
    if back_enabled:
        result['method']='back_translation_and_heuristics'
        try:providers.ready(p)
        except ValueError as e:result.update(status='partial',unavailable_reason=str(e));back_enabled=False
    for index,b in enumerate(blocks):
        if cancel_event.is_set():return None
        bid=str(b['id']);original=b['text'];translated=translations.get(bid,'');flags=inspect_pair(original,translated,source,target,opts['rules'])
        back=None
        if back_enabled and index<len(selected):
            key=digest([translated,reverse['translation'],p])
            if key in saved:back=saved[key]
            else:
                try:
                    back=providers.translate([translated],reverse)[0];saved[key]=back;atomic_json(cache_path,saved)
                except Exception as e:
                    from .settings import RemoteError
                    import logging
                    logging.warning('Translation review unavailable (%s)',type(e).__name__)
                    result.update(status='partial',unavailable_reason=str(e) if isinstance(e,(ValueError,RemoteError)) else 'Сервис проверки недоступен.');back_enabled=False
            if back is not None:
                result['back_translated_segments']+=1
                a=set(words(original));z=set(words(back))
                # Low lexical agreement is a request for human attention, never a rejection.
                if len(a)>opts['rules']['back_min_words'] and len(a&z)/max(len(a),1)<opts['rules']['back_overlap_ratio']:flags.append('back_translation_differs')
        result['checked_segments']+=1
        if flags:result['issues'].append({'block_id':bid,'codes':flags,'messages':[opts['labels'][k] for k in flags],'source':original,'translation':translated,**({'back_translation':back} if back else {})})
        if index%5==0:progress(index+1,len(blocks))
    result['issue_count']=len(result['issues']);result['note']='Автоматические признаки ошибок и обратный перевод помогают найти подозрительные места, но не доказывают сохранность смысла. Повторная проверка той же моделью может повторить её ошибки.'
    atomic_json(directory/'quality-report.json',result)
    return {k:v for k,v in result.items() if k!='issues'}
