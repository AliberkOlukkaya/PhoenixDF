"""Safe provider-response normalization shared by chat and material pipelines."""
import json,re

TEXT_KEYS=("answer","message","content","response","summary")

def _decode(value,depth=0):
    if depth>4:return value
    if isinstance(value,str):
        text=value.strip()
        for candidate in (text,_json_slice(text)):
            if candidate:
                try:return _decode(json.loads(candidate),depth+1)
                except (json.JSONDecodeError,TypeError):pass
        return text.replace("\\r\\n","\n").replace("\\n","\n")
    if isinstance(value,dict):
        if "data" in value and isinstance(value["data"],(dict,str)):return _decode(value["data"],depth+1)
        for key in TEXT_KEYS:
            if key in value:return _decode(value[key],depth+1)
    return value

def _json_slice(text):
    start=text.find("{")
    if start<0:return None
    depth=0;quoted=False;escaped=False
    for index,char in enumerate(text[start:],start):
        if escaped:escaped=False;continue
        if char=="\\" and quoted:escaped=True;continue
        if char=='"':quoted=not quoted;continue
        if quoted:continue
        if char=="{":depth+=1
        elif char=="}":
            depth-=1
            if depth==0:return text[start:index+1]
    return None

def normalize_assistant_response(payload):
    original=payload;message=_decode(payload)
    if not isinstance(message,str) or not message.strip():raise ValueError("Assistant message is empty")
    if isinstance(original,str) and message==original.strip() and ("follow_up_questions" in original or original.lstrip().startswith(('{"answer"','{"message"'))):
        raise ValueError("Malformed assistant metadata")
    sources=[];follow=[]
    obj=original
    if isinstance(obj,str):
        try:obj=json.loads(_json_slice(obj) or obj)
        except (json.JSONDecodeError,TypeError):obj={}
    if isinstance(obj,dict):
        data=obj.get("data") if isinstance(obj.get("data"),dict) else obj
        if isinstance(data.get("sources"),list):sources=data["sources"]
        if isinstance(data.get("follow_up_questions"),list):follow=[x.strip() for x in data["follow_up_questions"] if isinstance(x,str) and x.strip()][:3]
    return {"message":message.strip(),"sources":sources,"follow_up_questions":follow}

def normalize_flashcards(payload,max_cards=12):
    value=payload
    if isinstance(value,str):
        try:value=json.loads(_json_slice(value) or value)
        except json.JSONDecodeError:return []
    if isinstance(value,dict):value=value.get("flashcards",value.get("cards",[]))
    if not isinstance(value,list):return []
    cards=[];seen=set()
    pairs=(("front","back"),("question","answer"),("term","definition"),("title","content"))
    for item in value:
        if not isinstance(item,dict):continue
        front=back=""
        for left,right in pairs:
            if isinstance(item.get(left),str) and isinstance(item.get(right),str):front,back=item[left].strip(),item[right].strip();break
        if not front or not back:continue
        key=re.sub(r"\s+"," ",front.lower())
        if key in seen:continue
        seen.add(key);cards.append({"front":front[:500],"back":back[:1200],"question":front[:500],"answer":back[:1200]})
        if len(cards)>=max_cards:break
    return cards
