'''
Cadastro de usuários e atribuições (dataset/attributions.toml)

Usado pela tela de administração (api/admin.py) e pelo terminal
(scripts/manage_users.py). Cria usuários, atribui tópicos e cria os arquivos
de anotação em branco (dataset/annotations/<usuário>/<tópico>.json) a partir
das keyphrases coletadas (dataset/keyphrases/collected/<tópico>.tsv). As
senhas são gravadas como hash bcrypt.

O arquivo de atribuições só recebe tabelas novas no final, ou a troca de
linhas da tabela de um usuário (senha e papel), então o conteúdo existente é
mantido como está. Arquivos de anotação que já existem nunca são
sobrescritos.

A cada mudança, o mapeamento de quem anota ou adjudica cada tópico, sem
senhas nem papéis, é regravado em dataset/annotations/attributions.json. Ele
fica junto das anotações e é versionado com elas, para que as métricas de
concordância (scripts/agreement_report.py) possam ser refeitas sem o
cadastro.
'''
import csv
import json
import logging
import os
import re
import secrets
from pathlib import Path

import tomli

from keyphrase_curation.util.security import \
    get_password_hash, verify_password

# passlib 1.7.4 warns (with a traceback) that it cannot read the version
# of bcrypt 4; hashing works
logging.getLogger('passlib').setLevel(logging.ERROR)

USERNAME_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{2,31}$')
TOPIC_PATTERN = re.compile(r'^[a-z0-9_]+$')
TABLE_HEADER_PATTERN = re.compile(r'^\s*\[\s*([^\]\s]+)\s*\]')
PASSWORD_LINE_PATTERN = re.compile(r'^\s*password\s*=')
ROLE_LINE_PATTERN = re.compile(r'^\s*role\s*=')
ADMIN_ROLE = 'admin'
MIN_PASSWORD_LENGTH = 8
# relative to the dataset, next to the annotation files it describes
MAPPING_RELATIVE_PATH = Path('annotations') / 'attributions.json'


class ManageUsersError(Exception):
    '''Invalid change: nothing is changed'''


def generate_password():
    return secrets.token_urlsafe(12)


def check_password(password):
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ManageUsersError(
            f'a senha deve ter pelo menos {MIN_PASSWORD_LENGTH} caracteres')


def blank_annotation(collected_filepath, cluster_ids_length):
    '''Annotation data with every keyphrase of the topic and empty clusters,
    in the format of dataset/annotations/<user>/<topic>.json'''
    with open(collected_filepath, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    # keyphrase ids follow the order of the rows, as in the existing files
    keyphrases = {
        str(keyphrase_id): {
            'keyphrase': row['keyphrase'],
            # some files spell the column "colected_from"
            'collected_from':
                row.get('collected_from', row.get('colected_from', '')),
        }
        for keyphrase_id, row in enumerate(rows, 1)
    }
    clusters = {
        str(cluster_id): {
            'keyphrases': [],
            'selected': 0,
            'keyphrase1_selected': 0,
            'keyphrase2_selected': 0,
            'alias': '',
        }
        for cluster_id in range(1, cluster_ids_length + 1)
    }
    return {'keyphrases': keyphrases, 'clusters': clusters}


class Attributions:
    '''The attributions file and the annotation files of the dataset'''

    def __init__(self, dataset_path, attributions_filepath,
                 cluster_ids_length):
        self.dataset_path = Path(dataset_path)
        self.filepath = Path(attributions_filepath)
        self.cluster_ids_length = cluster_ids_length
        self.text = ''
        if self.filepath.exists():
            # newline='' keeps the line endings of the file
            with open(self.filepath, encoding='utf-8', newline='') as f:
                self.text = f.read()
        self.newline = '\r\n' if '\r\n' in self.text else '\n'
        self.data = self._parse(self.text)

    @staticmethod
    def _parse(text):
        try:
            return tomli.loads(text)
        except tomli.TOMLDecodeError as e:
            raise ManageUsersError(f'arquivo de atribuições inválido: {e}')

    # queries

    def users(self):
        return sorted(self.data)

    def attributions(self, user):
        return self.data.get(user, {}).get('attributions', {})

    def is_admin(self, user):
        return self.data.get(user, {}).get('role') == ADMIN_ROLE

    def collected_filepath(self, topic):
        return self.dataset_path / 'keyphrases' / 'collected' / f'{topic}.tsv'

    def embeddings_filepath(self, topic):
        return self.dataset_path / 'keyphrases' / 'embeddings' / f'{topic}.pkl'

    def json_filepath(self, target):
        return (self.dataset_path / target).with_suffix('.json')

    def available_topics(self):
        collected_path = self.dataset_path / 'keyphrases' / 'collected'
        return sorted(path.stem for path in collected_path.glob('*.tsv'))

    def topics(self):
        '''Topics with collected keyphrases; only the ones with embeddings
        can be attributed'''
        return [
            {'name': topic,
             'has_embeddings': self.embeddings_filepath(topic).exists()}
            for topic in self.available_topics()
        ]

    def summary(self):
        '''Users with their role and attributions'''
        users = []
        for user in self.users():
            annotator_topics = []
            adjudications = []
            missing_files = []
            for topic, attribution in sorted(self.attributions(user).items()):
                files = attribution.get('annotation_files', {})
                target = files.get('target')
                if not target or not self.json_filepath(target).exists():
                    missing_files.append(topic)
                if attribution.get('profile') == 'adjudicator':
                    adjudications.append({
                        'topic': topic,
                        'annotators': [Path(source).parent.name
                                       for source in files.get('sources', [])],
                    })
                else:
                    annotator_topics.append(topic)
            users.append({
                'username': user,
                'is_admin': self.is_admin(user),
                'annotator_topics': annotator_topics,
                'adjudications': adjudications,
                'missing_files': missing_files,
            })
        return users

    def mapping(self):
        '''{user: {topic: attribution}} of the users with topics, without
        passwords and roles: who annotates or adjudicates each topic, and in
        which files'''
        return {user: self.attributions(user) for user in self.users()
                if self.attributions(user)}

    def mapping_filepath(self):
        return self.dataset_path / MAPPING_RELATIVE_PATH

    # checks

    def check_new_user(self, user):
        if not USERNAME_PATTERN.match(user):
            raise ManageUsersError(
                f'nome de usuário inválido: {user} (use de 3 a 32 letras '
                'minúsculas, números, "_" ou "-")')
        if user in self.data:
            raise ManageUsersError(f'o usuário {user} já existe')

    def check_user(self, user):
        if user not in self.data:
            raise ManageUsersError(f'o usuário {user} não existe')

    def check_topic(self, user, topic):
        if not TOPIC_PATTERN.match(topic) \
                or not self.collected_filepath(topic).exists():
            raise ManageUsersError(
                f'tópico desconhecido: {topic} (tópicos com keyphrases '
                f'coletadas: {", ".join(self.available_topics())})')
        if not self.embeddings_filepath(topic).exists():
            raise ManageUsersError(
                f'o tópico {topic} não tem embeddings '
                f'({self.embeddings_filepath(topic)}); sem eles a tela de '
                'agrupamento não abre')
        if topic in self.attributions(user):
            raise ManageUsersError(
                f'o tópico {topic} já está atribuído a {user}')

    # changes

    def _append(self, block):
        text = self.text
        if text and not text.endswith('\n'):
            text += self.newline
        if text:
            text += self.newline
        text += block.replace('\n', self.newline)
        self.data = self._parse(text)
        self.text = text

    def _user_table(self, user):
        '''(lines of the file, index of the first and of the line after the
        last line of the [user] table)'''
        lines = self.text.splitlines(keepends=True)
        start = end = None
        for i, line in enumerate(lines):
            header = TABLE_HEADER_PATTERN.match(line)
            if not header:
                continue
            if start is not None:
                end = i
                break
            if header.group(1) == user:
                start = i
        if start is None:
            raise ManageUsersError(
                f'tabela de {user} não encontrada no arquivo')
        return lines, start, len(lines) if end is None else end

    def add_user(self, user, password, admin=False):
        self.check_new_user(user)
        role = f'role = "{ADMIN_ROLE}"\n' if admin else ''
        self._append(
            f'[{user}]\n'
            f'password = "{get_password_hash(password)}"\n'
            f'{role}'
            f'\n'
            f'[{user}.attributions]\n')

    def assign(self, user, topic):
        '''Attributes the topic to the user, as annotator'''
        self.check_user(user)
        self.check_topic(user, topic)
        target = f'annotations/{user}/{topic}.kpc'
        source = f'keyphrases/collected/{topic}.tsv'
        self._append(
            f'[{user}.attributions.{topic}]\n'
            f'profile = "annotator"\n'
            f'annotation_files.source = "{source}"\n'
            f'annotation_files.target = "{target}"\n'
            f'annotation_status = "assigned"\n'
            f'annotation_task = "keyphrase_clustering"\n')
        return target

    def assign_adjudicator(self, user, topic, annotators):
        '''Attributes the topic to the user, as adjudicator of the two
        annotators'''
        self.check_user(user)
        self.check_topic(user, topic)
        if len(annotators) != 2 or len(set(annotators)) != 2 \
                or user in annotators:
            raise ManageUsersError(
                'informe dois anotadores diferentes do adjudicador')
        sources = []
        for annotator in annotators:
            attribution = self.attributions(annotator).get(topic, {})
            if attribution.get('profile') != 'annotator':
                raise ManageUsersError(
                    f'{annotator} não é anotador do tópico {topic}')
            sources.append(attribution['annotation_files']['target'])
        target = f'annotations/{user}/{topic}.kpc'
        sources_list = ', '.join(f'"{source}"' for source in sources)
        self._append(
            f'[{user}.attributions.{topic}]\n'
            f'profile = "adjudicator"\n'
            f'annotation_files.sources = [{sources_list}]\n'
            f'annotation_files.target = "{target}"\n'
            f'annotation_status = "assigned"\n'
            f'annotation_task = "keyphrase_clustering"\n')
        return target

    def set_password(self, user, password):
        '''Replaces the password line in the table of the user'''
        self.check_user(user)
        lines, start, end = self._user_table(user)
        replaced = 0
        for i in range(start + 1, end):
            if PASSWORD_LINE_PATTERN.match(lines[i]):
                ending = lines[i][len(lines[i].rstrip('\r\n')):] \
                    or self.newline
                lines[i] = \
                    f'password = "{get_password_hash(password)}"{ending}'
                replaced += 1
        if replaced != 1:
            raise ManageUsersError(
                f'linha de senha de {user} não encontrada no arquivo')
        text = ''.join(lines)
        data = self._parse(text)
        if not verify_password(password, data[user]['password']):
            raise ManageUsersError('a troca de senha falhou')
        self.text, self.data = text, data

    def set_admin(self, user, admin=True):
        '''Gives (or takes away) the admin role of the user'''
        self.check_user(user)
        lines, start, end = self._user_table(user)
        table = [line for line in lines[start + 1:end]
                 if not ROLE_LINE_PATTERN.match(line)]
        if admin:
            # right after the header: keys of a table come before its
            # sub-tables
            table.insert(0, f'role = "{ADMIN_ROLE}"{self.newline}')
        text = ''.join(lines[:start + 1] + table + lines[end:])
        data = self._parse(text)
        if (data[user].get('role') == ADMIN_ROLE) != admin:
            raise ManageUsersError('a troca de papel falhou')
        self.text, self.data = text, data

    def create_blank_file(self, target):
        '''Creates the blank annotation file of the target, if it does not
        exist; returns True if it was created'''
        json_filepath = self.json_filepath(target)
        if json_filepath.exists():
            return False
        topic = json_filepath.stem
        data = blank_annotation(
            self.collected_filepath(topic), self.cluster_ids_length)
        json_filepath.parent.mkdir(parents=True, exist_ok=True)
        with open(json_filepath, 'w') as f:
            json.dump(data, f, indent=4)
        return True

    def export_mapping(self):
        '''Writes the mapping to annotations/attributions.json; keys are
        sorted, so a change shows up as a small diff'''
        filepath = self.mapping_filepath()
        filepath.parent.mkdir(parents=True, exist_ok=True)
        tmp_filepath = filepath.with_name(filepath.name + '.tmp')
        with open(tmp_filepath, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(self.mapping(), f, indent=4, sort_keys=True,
                      ensure_ascii=False)
            f.write('\n')
        os.replace(tmp_filepath, filepath)
        return filepath

    def save(self):
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        tmp_filepath = self.filepath.with_name(self.filepath.name + '.tmp')
        with open(tmp_filepath, 'w', encoding='utf-8', newline='') as f:
            f.write(self.text)
        # the backend reads the file on every request: swap it in one step
        os.replace(tmp_filepath, self.filepath)
        self.export_mapping()
