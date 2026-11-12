'''
Administração do cadastro: usuários, tópicos de anotadores e duplas de
adjudicação. Só para usuários com role = "admin" no attributions.toml; as
regras ficam em model/user_admin.py, as mesmas do scripts/manage_users.py.
'''
import threading
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from keyphrase_curation import config
from keyphrase_curation.controller.user_attribution \
    import UserAttributionController
from keyphrase_curation.model.user_admin import \
    Attributions, ManageUsersError, check_password, generate_password
from keyphrase_curation.util.security import get_current_user

router = APIRouter()

# each change reads, edits and rewrites attributions.toml: one at a time
_changes_lock = threading.Lock()


class NewUser(BaseModel):
    username: str
    # empty: a random password is generated and returned once
    password: Optional[str] = None
    topics: List[str] = []


class TopicList(BaseModel):
    topics: List[str]


class Adjudication(BaseModel):
    topic: str
    # annotator 1 is the reference for the cluster numbering
    annotators: List[str]


class NewPassword(BaseModel):
    # empty: a random password is generated and returned once
    password: Optional[str] = None


def require_admin(user: str = Depends(get_current_user)):
    if not UserAttributionController().is_admin(user):
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return user


def load_attributions():
    return Attributions(config['dataset_path'],
                        config['attributions_filepath'],
                        config['cluster_ids_length'])


def apply_change(change):
    '''Runs change(attributions), which returns the annotation targets to
    create; then creates the blank files and saves the attributions. An
    invalid change answers 400 and changes nothing.'''
    with _changes_lock:
        try:
            attributions = load_attributions()
            targets = change(attributions)
        except ManageUsersError as e:
            raise HTTPException(status_code=400, detail=str(e))
        # blank files first: a failure here leaves the attributions untouched
        for target in targets:
            attributions.create_blank_file(target)
        attributions.save()


def password_or_generated(password):
    '''(password, generated)'''
    if password:
        return password, False
    return generate_password(), True


@router.get("/users")
def list_users(admin: str = Depends(require_admin)):
    try:
        return {"users": load_attributions().summary()}
    except ManageUsersError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/topics")
def list_topics(admin: str = Depends(require_admin)):
    try:
        return {"topics": load_attributions().topics()}
    except ManageUsersError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/users")
def create_user(new_user: NewUser, admin: str = Depends(require_admin)):
    password, generated = password_or_generated(new_user.password)

    def change(attributions):
        attributions.check_new_user(new_user.username)
        check_password(password)
        attributions.add_user(new_user.username, password)
        return [attributions.assign(new_user.username, topic)
                for topic in new_user.topics]

    apply_change(change)
    return {"username": new_user.username,
            "generated_password": password if generated else None}


@router.post("/users/{username}/topics")
def assign_topics(username: str, topic_list: TopicList,
                  admin: str = Depends(require_admin)):
    def change(attributions):
        if not topic_list.topics:
            raise ManageUsersError('escolha pelo menos um tópico')
        return [attributions.assign(username, topic)
                for topic in topic_list.topics]

    apply_change(change)
    return {"username": username, "topics": topic_list.topics}


@router.post("/users/{username}/adjudications")
def assign_adjudication(username: str, adjudication: Adjudication,
                        admin: str = Depends(require_admin)):
    def change(attributions):
        return [attributions.assign_adjudicator(
            username, adjudication.topic, adjudication.annotators)]

    apply_change(change)
    return {"username": username, "topic": adjudication.topic,
            "annotators": adjudication.annotators}


@router.post("/users/{username}/password")
def reset_password(username: str, new_password: NewPassword,
                   admin: str = Depends(require_admin)):
    password, generated = password_or_generated(new_password.password)

    def change(attributions):
        attributions.check_user(username)
        check_password(password)
        attributions.set_password(username, password)
        return []

    apply_change(change)
    return {"username": username,
            "generated_password": password if generated else None}
