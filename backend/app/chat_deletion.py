"""Purge chat text while retaining minimal IDs required by completed actions."""
from fastapi import HTTPException
from sqlalchemy import delete, select, update

from .database import (Approval, ChatMemoryTurn, Citation, Conversation, ConversationContextReset,
    DeletedConversation, Evaluation, Message, Run, RunEvent, ScheduledRun, ToolCall, WebSource)
from .harness import TERMINAL
from .database import ChatFile


def delete_chat(db, app, conversation):
    claimed = db.execute(update(Conversation).where(Conversation.id==conversation.id,Conversation.active_run_id.is_(None)).values(active_run_id='deleting'))
    runs = list(db.scalars(select(Run).where(Run.conversation_id==conversation.id)))
    if not claimed.rowcount or any(run.status not in TERMINAL for run in runs):
        db.rollback()
        raise HTTPException(409,'Stop the running or waiting action before deleting this chat.')
    # Purge all namespaces, including specialist checkpoints, through the saver API.
    for thread_id in [f'{conversation.workspace_id}:{conversation.id}', *[f'{run.workspace_id}:{run.conversation_id}:{run.id}' for run in runs]]:
        app.state.checkpointer.delete_thread(thread_id)
    ids = [run.id for run in runs]
    message_ids = select(Message.id).where(Message.conversation_id==conversation.id)
    db.execute(delete(Citation).where(Citation.message_id.in_(message_ids)))
    db.execute(delete(WebSource).where(WebSource.message_id.in_(message_ids)))
    db.execute(delete(ChatFile).where(ChatFile.message_id.in_(message_ids)))
    db.execute(delete(Message).where(Message.conversation_id==conversation.id))
    db.execute(delete(ConversationContextReset).where(ConversationContextReset.conversation_id==conversation.id))
    db.execute(delete(ChatMemoryTurn).where(ChatMemoryTurn.run_id.in_(ids)))
    db.execute(delete(RunEvent).where(RunEvent.run_id.in_(ids)))
    db.execute(delete(Approval).where(Approval.run_id.in_(ids)))
    # Completed notes/actions have foreign keys to their ledger. Keep only the
    # identifiers and status needed for those independent artifacts.
    db.execute(update(ToolCall).where(ToolCall.run_id.in_(ids)).values(arguments={},result=None,error=None))
    db.execute(update(Run).where(Run.id.in_(ids)).values(config={'name':'Deleted chat','model':'deleted'},error=None))
    db.execute(update(Evaluation).where((Evaluation.baseline_run_id.in_(ids)) | (Evaluation.team_run_id.in_(ids))).values(prompt='',required_terms=[]))
    db.execute(update(ScheduledRun).where(ScheduledRun.run_id.in_(ids)).values(prompt='',run_id=None,error='Chat deleted'))
    db.execute(update(Conversation).where(Conversation.id==conversation.id).values(title='Deleted chat',active_run_id=None))
    db.add(DeletedConversation(conversation_id=conversation.id))
    db.commit()
