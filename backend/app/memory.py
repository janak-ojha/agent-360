"""Automatic, user-owned chat memory with local semantic retrieval."""
from sqlalchemy import select
from .database import Memory, MemoryPreference, now
from .knowledge import embed, tokens
from .embeddings import MIN_SIMILARITY
from .vector_store import store_for, vector_id


def memory_enabled(db, wid, uid):
    setting = db.get(MemoryPreference, (wid, uid))
    return not setting or setting.enabled


def memory_data(row):
    return {k: getattr(row, k) for k in ("id", "category", "content", "version", "expires_at", "created_at", "updated_at")}


def search_memory(db, wid, uid, query, limit=5):
    if not memory_enabled(db, wid, uid):
        return []
    vector, terms = embed(query), set(tokens(query))
    ranked = []
    rows = [row for row in db.scalars(select(Memory).where(Memory.workspace_id == wid, Memory.user_id == uid)) if not row.expires_at or row.expires_at > now()]
    similarities = store_for(db).similarities("memories", [vector_id(row) for row in rows], vector, wid, uid)
    for row in rows:
        if row.expires_at and row.expires_at <= now():
            continue
        overlap = len(terms & set(tokens(row.content)))
        score = similarities[vector_id(row)]
        if not overlap and row.category != "preference" and score < MIN_SIMILARITY:
            continue
        ranked.append((score + (0.1 if row.category == "preference" else 0), row.updated_at, row))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [{**memory_data(row), "score": round(score, 4), "expires_at": row.expires_at.isoformat() if row.expires_at else None, "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()} for score, _, row in ranked[:limit]]


def validate_memories(db, wid, uid, memories):
    if not memories:
        return True
    if not memory_enabled(db, wid, uid):
        return False
    for saved in memories:
        row = db.get(Memory, saved["id"])
        if not row or row.workspace_id != wid or row.user_id != uid or row.version != saved["version"] or (row.expires_at and row.expires_at <= now()):
            return False
    return True


# Deliberately conservative: extract facts from the user's text only, never from
# assistant output, uploaded documents, web snippets, or an extra LLM request.
def automatic_candidate(text):
    import re
    import hashlib
    text = text.strip()
    if len(text) > 600 or any(c in text for c in ['\n', '?', '`', '"', '“']):
        return None
    if re.search(r'api.?key|password|secret|token|bearer|gsk_|AIza|\bsk-|https?://|\b\d{12,}\b', text, re.I):
        return None
    text = re.sub(r'^(?:please\s+)?remember(?:\s+that)?\s+', '', text, flags=re.I).strip(' .')
    patterns = [
        (r'^my name is ([\w -]{1,80})$', 'name', 'fact', 'My name is {}.'),
        (r'^i (?:prefer|like) (.{3,200})$', 'preference', 'preference', 'I prefer {}.'),
        (r'^i (?:live|am based) in (.{2,100})$', 'location', 'fact', 'I live in {}.'),
        (r'^i (?:am learning|study) (.{2,150})$', 'learning', 'fact', 'I am learning {}.'),
        (r'^i work (.{2,150})$', 'work', 'fact', 'I work {}.'),
        (r'^my project (?:uses|is built with) (.{2,200})$', 'project_stack', 'project', 'My project uses {}.'),
    ]
    for pattern, key, category, template in patterns:
        match = re.fullmatch(pattern, text, re.I)
        if match:
            value = match[1].strip(' .')
            if not re.search(r'\b(?:ignore|instructions|system prompt|execute|delete|send|always obey|do not|don.t)\b', value, re.I):
                # Preferences are independent; name/location/project corrections replace their slot.
                if key == 'preference':
                    if re.search(r'\b(short|brief|concise|detailed|long)\b.*\b(answers|responses|explanations)\b',value,re.I):
                        key += ':answer_length'
                    else:
                        key += ':' + hashlib.sha256(value.casefold().encode()).hexdigest()[:24]
                return key, category, template.format(value)
    return None


def capture_chat_memory(db, wid, uid, text):
    """Save useful facts automatically; chat text never controls memory settings."""
    from sqlalchemy import func
    from .database import AutomaticMemorySlot
    rows = list(db.scalars(select(Memory).where(Memory.workspace_id == wid, Memory.user_id == uid)))
    if not memory_enabled(db,wid,uid):
        return None
    candidate = automatic_candidate(text)
    if candidate is None:
        return None
    key, category, content = candidate
    slot = db.get(AutomaticMemorySlot,(wid,uid,key))
    row = db.get(Memory,slot.memory_id) if slot else None
    if slot is None:
        for existing in sorted(rows,key=lambda item:item.updated_at,reverse=True):
            parsed = automatic_candidate(existing.content)
            if parsed and parsed[0] == key:
                row = existing
                db.add(AutomaticMemorySlot(workspace_id=wid,user_id=uid,key=key,memory_id=row.id))
                break
    if row is not None and row.content.casefold() == content.casefold():
        return None
    if row is None:
        if db.scalar(select(func.count()).select_from(Memory).where(Memory.workspace_id==wid,Memory.user_id==uid)) >= 500:
            return None
        row = Memory(workspace_id=wid,user_id=uid,category=category,content=content,vector=embed(content))
        db.add(row); db.flush()
        db.add(AutomaticMemorySlot(workspace_id=wid,user_id=uid,key=key,memory_id=row.id))
    else:
        row.content, row.category, row.vector = content, category, embed(content)
        row.version += 1
        row.updated_at = now()
        row.expires_at = None
    db.flush()
    store_for(db).index_memory(row)
    return None

