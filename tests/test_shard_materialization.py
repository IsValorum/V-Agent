"""Shard profiles on an engine without --ple: the parts are put in place as hard links (§08-12).

`engram.apply_parts` renames and unlinks files in the model's own folder, so every case checks the folder it
leaves behind: the link in place, the model's original kept beside it as `<part>.vagent-default`, and nothing
lost when the profile goes back to the model's own.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path('agent').resolve()), str(Path('tools').resolve())]
import engram


def _split(folder, total=2):
    """A split model: `<base>-00001-of-0000N.gguf` …, each part with recognizable bytes."""
    files = [Path(folder) / ('Model-35B-%05d-of-%05d.gguf' % (index, total)) for index in range(1, total + 1)]
    for index, item in enumerate(files):
        item.write_bytes(b'own %d' % index)
    return files


class ShardMaterializationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)

    def test_an_alternate_part_is_linked_in_place_and_the_original_is_kept(self):
        own = _split(self.folder)
        alt = self.folder / 'tabla-alternativa.gguf_file'
        alt.write_bytes(b'alternate table')
        result = engram.apply_parts(own[0], [str(alt)])
        self.assertEqual(result, {'parts': {own[1].name: str(alt)}, 'restored': []})
        self.assertEqual(own[1].read_bytes(), b'alternate table')
        self.assertEqual(os.stat(own[1]).st_ino, os.stat(alt).st_ino)         # a link, nothing copied
        self.assertEqual(self.folder.joinpath(own[1].name + engram.BACKUP_SUFFIX).read_bytes(), b'own 1')
        self.assertTrue(alt.is_file())                                        # the source stays where it was

    def test_choices_fill_the_slots_in_order(self):
        own = _split(self.folder, total=3)
        first = self.folder / 'primera.gguf_file'
        second = self.folder / 'segunda.gguf_file'
        first.write_bytes(b'first choice')
        second.write_bytes(b'second choice')
        result = engram.apply_parts(own[0], [str(first)])                     # one choice: the first slot only
        self.assertEqual(result, {'parts': {own[1].name: str(first)}, 'restored': []})
        self.assertEqual(own[1].read_bytes(), b'first choice')
        self.assertEqual(own[2].read_bytes(), b'own 2')                       # the rest, as the model came with it
        result = engram.apply_parts(own[0], [str(first), str(second)])
        self.assertEqual(sorted(result['parts']), sorted([own[1].name, own[2].name]))
        self.assertEqual(own[1].read_bytes(), b'first choice')
        self.assertEqual(own[2].read_bytes(), b'second choice')

    def test_going_back_to_the_model_s_own_restores_the_folder(self):
        own = _split(self.folder)
        alt = self.folder / 'tabla-alternativa.gguf_file'
        alt.write_bytes(b'alternate table')
        engram.apply_parts(own[0], [str(alt)])
        result = engram.apply_parts(own[0], [])
        self.assertEqual(result, {'parts': {}, 'restored': [own[1].name]})
        self.assertEqual(own[1].read_bytes(), b'own 1')
        self.assertFalse(Path(str(own[1]) + engram.BACKUP_SUFFIX).exists())

    def test_reapplying_a_profile_leaves_the_kept_original_alone(self):
        own = _split(self.folder)
        alt = self.folder / 'tabla-alternativa.gguf_file'
        other = self.folder / 'otra-tabla.gguf_file'
        alt.write_bytes(b'alternate table')
        other.write_bytes(b'other table')
        engram.apply_parts(own[0], [str(alt)])
        engram.apply_parts(own[0], [str(other)])                              # a second profile, same slot
        self.assertEqual(own[1].read_bytes(), b'other table')
        self.assertEqual(Path(str(own[1]) + engram.BACKUP_SUFFIX).read_bytes(), b'own 1')
        engram.apply_parts(own[0], [])
        self.assertEqual(own[1].read_bytes(), b'own 1')

    def test_choosing_the_part_the_model_already_uses_changes_nothing(self):
        own = _split(self.folder)
        result = engram.apply_parts(own[0], [str(own[1])])
        self.assertEqual(result, {'parts': {}, 'restored': []})
        self.assertEqual(own[1].read_bytes(), b'own 1')
        self.assertFalse(Path(str(own[1]) + engram.BACKUP_SUFFIX).exists())

    def test_a_shard_that_is_no_longer_there_leaves_the_folder_as_it_was(self):
        own = _split(self.folder)
        alt = self.folder / 'tabla-alternativa.gguf_file'
        alt.write_bytes(b'alternate table')
        engram.apply_parts(own[0], [str(alt)])
        alt.unlink()                                                          # the folder moved on its own
        with self.assertRaises(ValueError) as caught:
            engram.apply_parts(own[0], [str(alt)])
        self.assertIn('ya no está en su carpeta', str(caught.exception))
        self.assertEqual(own[1].read_bytes(), b'alternate table')             # the link in use still holds
        self.assertEqual(Path(str(own[1]) + engram.BACKUP_SUFFIX).read_bytes(), b'own 1')

    def test_a_link_the_system_refuses_is_said_and_the_original_comes_back(self):
        own = _split(self.folder)
        alt = self.folder / 'tabla-alternativa.gguf_file'
        alt.write_bytes(b'alternate table')
        with mock.patch.object(engram.os, 'link', side_effect=OSError('different volume')):
            with self.assertRaises(ValueError) as caught:
                engram.apply_parts(own[0], [str(alt)])
        self.assertIn('No se pudo enlazar', str(caught.exception))
        self.assertEqual(own[1].read_bytes(), b'own 1')                       # nothing left unlinked
        self.assertFalse(Path(str(own[1]) + engram.BACKUP_SUFFIX).exists())


if __name__ == '__main__':
    unittest.main()
