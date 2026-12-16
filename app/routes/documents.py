"""The document vault: bills, receipts, payment proofs, insurance papers and other records.

Files are only ever sent to their owner (own_document() gives everyone else 404),
with headers that stop the browser guessing the type or caching the file.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlmodel import Session, or_, select

from app.auth import current_user
from app.csrf import verify_csrf
from app.database import get_session
from app.forms import check_text
from app.models import Commitment, Document, User
from app.templating import render
from app.uploads import read_upload, safe_filename

router = APIRouter()

DOC_CATEGORIES = {
    "bill": "Bill",
    "receipt": "Receipt",
    "payment_proof": "Payment proof",
    "insurance": "Insurance",
    "financial_record": "Financial record",
    "other": "Other",
}


def own_document(session: Session, user: User, doc_id: int) -> Document:
    doc = session.get(Document, doc_id)
    if doc is None or doc.user_id != user.id:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


def list_documents(session: Session, user: User, q: str, category: str) -> list:
    # Only the columns the list needs: the file bytes are not loaded for a list.
    query = select(Document.id, Document.title, Document.category, Document.original_name, Document.content_type,
                   Document.size_bytes, Document.note, Document.uploaded_at).where(Document.user_id == user.id)
    if category in DOC_CATEGORIES:
        query = query.where(Document.category == category)
    q = q.strip()[:60]
    if q:
        like = f"%{q}%"
        query = query.where(or_(Document.title.ilike(like), Document.note.ilike(like), Document.original_name.ilike(like)))
    return list(session.exec(query.order_by(Document.uploaded_at.desc(), Document.id.desc()).limit(200)).all())


def vault_page(request, user, session, q="", category="", errors=None):
    return render(request, "documents.html", status_code=400 if errors else 200, user=user, errors=errors,
                  documents=list_documents(session, user, q, category), q=q, category=category,
                  categories=DOC_CATEGORIES)


@router.get("/documents")
def documents_home(request: Request, q: str = "", category: str = "", user: User = Depends(current_user),
                   session: Session = Depends(get_session)):
    return vault_page(request, user, session, q, category)


@router.post("/documents", dependencies=[Depends(verify_csrf)])
async def upload_document(request: Request, file: UploadFile | None = File(None), title: str = Form(""),
                          category: str = Form("other"), note: str = Form(""),
                          user: User = Depends(current_user), session: Session = Depends(get_session)):
    data, content_type, error = await read_upload(file)
    errors = [error] if error else []
    if category not in DOC_CATEGORIES:
        errors.append("Please choose a category.")
    clean_note, e = check_text(note, "the note", 200, required=False)
    errors += [e] if e else []
    name = safe_filename(file.filename) if file and file.filename else "document"
    clean_title, e = check_text(title or name.rsplit(".", 1)[0], "a title", 100)
    errors += [e] if e else []
    if errors:
        return vault_page(request, user, session, errors=errors)
    session.add(Document(user_id=user.id, title=clean_title, category=category, original_name=name,
                         content_type=content_type, size_bytes=len(data), data=data, note=clean_note))
    session.commit()
    return RedirectResponse("/documents", status_code=303)


@router.get("/documents/{doc_id}")
def document_page(doc_id: int, request: Request, user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    doc = own_document(session, user, doc_id)
    linked = session.exec(select(Commitment).where(Commitment.document_id == doc.id)).all()
    return render(request, "document.html", user=user, doc=doc, categories=DOC_CATEGORIES, linked=linked)


@router.get("/documents/{doc_id}/file")
def document_file(doc_id: int, download: int = 0, user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    doc = own_document(session, user, doc_id)
    disposition = "attachment" if download else "inline"
    return Response(doc.data, media_type=doc.content_type, headers={
        "Content-Disposition": f'{disposition}; filename="{safe_filename(doc.original_name)}"',
        "X-Content-Type-Options": "nosniff",          # the browser must not guess another type
        "Cache-Control": "private, no-store",         # never kept in shared or disk caches
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'",
        "Referrer-Policy": "no-referrer",
    })


@router.post("/documents/{doc_id}/edit", dependencies=[Depends(verify_csrf)])
def edit_document(doc_id: int, request: Request, title: str = Form(""), category: str = Form("other"),
                  note: str = Form(""), user: User = Depends(current_user), session: Session = Depends(get_session)):
    doc = own_document(session, user, doc_id)
    errors = []
    clean_title, e = check_text(title, "a title", 100)
    errors += [e] if e else []
    clean_note, e = check_text(note, "the note", 200, required=False)
    errors += [e] if e else []
    if category not in DOC_CATEGORIES:
        errors.append("Please choose a category.")
    if errors:
        return render(request, "document.html", status_code=400, user=user, doc=doc, categories=DOC_CATEGORIES,
                      errors=errors, linked=[])
    doc.title, doc.category, doc.note = clean_title, category, clean_note
    session.add(doc)
    session.commit()
    return RedirectResponse(f"/documents/{doc.id}", status_code=303)


@router.post("/documents/{doc_id}/delete", dependencies=[Depends(verify_csrf)])
def delete_document(doc_id: int, user: User = Depends(current_user), session: Session = Depends(get_session)):
    doc = own_document(session, user, doc_id)
    for c in session.exec(select(Commitment).where(Commitment.document_id == doc.id)).all():
        c.document_id = None
        session.add(c)
    session.flush()
    session.delete(doc)
    session.commit()
    return RedirectResponse("/documents", status_code=303)
