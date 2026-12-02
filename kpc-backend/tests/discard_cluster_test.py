import json
import os
import tempfile
import unittest

from keyphrase_curation.model.annotation import \
    ClusterAnnotation, KeyphraseCurationFile
from keyphrase_curation.model.cluster import cluster_title
from keyphrase_curation.model.keyphrase import KeyphraseEmbeddings

CLUSTER_IDS_LENGTH = 33
DISCARD = CLUSTER_IDS_LENGTH
TOPIC = 'death_penalty'
FIXTURES_PATH = os.path.join(os.getcwd(), 'tests', 'fixtures')


def blank_clusters():
    return {
        str(i): {'keyphrases': [], 'selected': 0, 'keyphrase1_selected': 0,
                 'keyphrase2_selected': 0, 'alias': ''}
        for i in range(1, CLUSTER_IDS_LENGTH + 1)}


class TestClusterTitle(unittest.TestCase):

    def test_title(self):
        self.assertEqual(cluster_title(5, 33), 'Cluster 5')
        self.assertEqual(cluster_title(33, 33),
                         'Cluster 33 (Cluster de descarte)')
        # ids come as text from the annotation files
        self.assertEqual(cluster_title('33', 33),
                         'Cluster 33 (Cluster de descarte)')
        self.assertEqual(cluster_title(33, 33, alias='33'),
                         'Cluster 33 (Cluster de descarte)')


class TestMoveOutOfCluster(unittest.TestCase):
    '''Every request reads the annotation file again, so the keyphrase is
    already in the cluster when it is taken out of it'''

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        embeddings = KeyphraseEmbeddings(TOPIC, FIXTURES_PATH)
        clusters = blank_clusters()
        clusters[str(DISCARD)]['keyphrases'] = [114, 120]
        clusters['3']['keyphrases'] = [1]
        data = {
            'keyphrases': {
                str(keyphrase.id): {'keyphrase': keyphrase.content}
                for keyphrase in embeddings.keyphrases},
            'clusters': clusters,
        }
        self.json_filepath = os.path.join(tmp.name, f'{TOPIC}.json')
        with open(self.json_filepath, 'w') as f:
            json.dump(data, f)
        self.curation_file = KeyphraseCurationFile(
            os.path.join(tmp.name, f'{TOPIC}.kpc'))

    def load(self):
        '''A new annotation read from the file, as a request does'''
        return ClusterAnnotation(
            topic=TOPIC, embeddings_path=FIXTURES_PATH,
            keyphrase_curation_file=self.curation_file,
            cluster_ids_length=CLUSTER_IDS_LENGTH)

    def saved_clusters(self):
        with open(self.json_filepath) as f:
            data = json.load(f)
        return {int(cluster_id): cluster['keyphrases']
                for cluster_id, cluster in data['clusters'].items()}

    def test_back_to_not_clustered(self):
        annotation = self.load()
        self.assertEqual(annotation.clustering[114 - 1], DISCARD)
        annotation.move_to_cluster(114, 0)
        self.assertEqual(annotation.clustering[114 - 1], 0)
        self.assertNotIn(
            114, annotation.get_cluster_by_id(DISCARD).get_keyphrase_ids())
        # save swallows errors and returns False: check it really saved
        self.assertTrue(annotation.save())
        clusters = self.saved_clusters()
        self.assertFalse(any(114 in ids for ids in clusters.values()))
        self.assertEqual(clusters[DISCARD], [120])
        self.assertEqual(clusters[3], [1])
        self.assertEqual(self.load().clustering[114 - 1], 0)

    def test_from_discard_to_other_cluster(self):
        annotation = self.load()
        annotation.move_to_cluster(114, 5)
        self.assertTrue(annotation.save())
        clusters = self.saved_clusters()
        self.assertEqual(clusters[5], [114])
        self.assertEqual(clusters[DISCARD], [120])
        self.assertEqual(self.load().clustering[114 - 1], 5)

    def test_in_and_out_in_the_same_annotation(self):
        annotation = self.load()
        annotation.move_to_cluster(2, 7)
        annotation.move_to_cluster(2, 0)
        self.assertTrue(annotation.save())
        clusters = self.saved_clusters()
        self.assertFalse(any(2 in ids for ids in clusters.values()))

    def test_not_clustered_cannot_be_taken_out(self):
        annotation = self.load()
        with self.assertRaises(AssertionError):
            annotation.move_to_cluster(2, 0)


if __name__ == '__main__':
    unittest.main()
