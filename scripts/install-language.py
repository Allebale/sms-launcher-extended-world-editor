#!/usr/bin/env python3
"""Install a language pack into the game folder (the working directory).

usage: install-language.py CODE NAME URL MD5 SIZE
       install-language.py CODE NAME --build FOLDER MD5 DISC

Downloads the pack from URL, checks its MD5, unpacks it (<CODE>/files/...)
into mods/languages/<CODE> in place of any earlier one, and records the
release in mods/languages/<CODE>/.release. SMS Launcher runs it through
texture-progress.py, which reports the download's progress.

With --build, the pack is a translation the launcher carries: FOLDER holds
text.po (the translation kit's text.pot filled in) and pictures/, redrawn
pictures as <archive>/<file>.svtx (b'SVTX', format, width, height, texels).
It is built from the player's own North American disc: the text with the
kit's make_translation_pack.py (in translation-kit/ beside this script), and
each picture as the disc's own .bti with its texels and size replaced. No
game files are downloaded. .release records MD5 (the launcher's, of the
folder), so a changed translation is built again.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile


def check_code(code):
    if not code.replace('-', '').replace('_', '').isalnum():
        sys.exit('error: bad language code %r' % code)


def without_pillow():
    """The kit's tools import Pillow for drawing letters into the fonts; a
    translation whose letters the fonts have never draws, so the game's
    Python needs no Pillow for it."""
    try:
        import PIL.Image  # noqa: F401
        return
    except ImportError:
        pass
    import types
    pil = types.ModuleType('PIL')
    for part in ('Image', 'ImageChops', 'ImageDraw', 'ImageFilter'):
        mod = types.ModuleType('PIL.' + part)
        setattr(pil, part, mod)
        sys.modules['PIL.' + part] = mod
    sys.modules['PIL'] = pil


# archives the game unpacks into a fixed buffer (make_language_packs.py)
BUFFER = {'/data/game_6.szs': 0x64000, '/data/guide.szs': 0x64000}


def put_pictures(disc, folder, out):
    """Each pictures/<archive>/<file>.svtx as that archive's .bti, the disc's own
    header (wrap, filters) with this picture's format, size and texels. An
    archive with pictures is written whole (files/data/<archive>), its other
    replaced files (the text) put in too: the port's replacing inside an
    archive keeps the old files and adds the new ones, and game_6.szs and
    guide.szs must still fit the game's buffer."""
    import struct
    from make_language_packs import Disc, Rarc, yaz0_decode, yaz0_store
    root = os.path.join(folder, 'pictures')
    if not os.path.isdir(root):
        return 0
    found = {}
    for base, _, names in os.walk(root):
        for n in sorted(names):
            if n.endswith('.svtx'):
                rel = os.path.relpath(os.path.join(base, n), root).replace(os.sep, '/')
                arc, _, member = rel.partition('.szs/')
                found.setdefault('/' + arc + '.szs', []).append(('/' + member[:-5] + '.bti', os.path.join(base, n)))
    us, done = Disc(disc), 0
    for arc in sorted(found):
        a = Rarc(yaz0_decode(us.read(arc)))
        n = 0
        for member, path in found[arc]:
            with open(path, 'rb') as f:
                data = f.read()
            if data[:4] != b'SVTX' or not a.has(member):
                print('  %s%s: not a picture this can put in, kept' % (arc, member), flush=True)
                continue
            fmt, w, h = struct.unpack('>BHH', data[4:9])
            old = a.get(member)
            if old[0] != fmt or old[8]:
                print('  %s%s: not the picture expected, kept' % (arc, member), flush=True)
                continue
            head = bytearray(old[:0x20])
            struct.pack_into('>HH', head, 2, w, h)
            head[0x10] = 0          # no mipmaps
            head[0x17] = 0          # max LOD
            head[0x18] = 1          # one image
            struct.pack_into('>I', head, 0x1C, 0x20)
            a.put(member, bytes(head) + data[9:])
            n += 1
        # the text already made for this archive, as files inside it
        inside = os.path.join(out, 'files', arc.strip('/'))
        moved = []
        if os.path.isdir(inside):
            for base, _, names in os.walk(inside):
                for m in names:
                    full = os.path.join(base, m)
                    member = '/' + os.path.relpath(full, inside).replace(os.sep, '/')
                    with open(full, 'rb') as f:
                        a.put(member, f.read())
                    moved.append(full)
        built = a.build()
        if len(built) > BUFFER.get(arc, 1 << 30):
            print('  %s would not fit the game\'s buffer with its pictures: they stay English' % arc, flush=True)
            continue
        if os.path.isdir(inside):
            shutil.rmtree(inside)
        with open(inside, 'wb') as f:
            f.write(yaz0_store(built))
        done += n
    return done


def build(code, name, folder, md5, disc):
    check_code(code)
    install = os.path.join('mods', 'languages', code)
    os.makedirs(os.path.dirname(install), exist_ok=True)
    print('Building the %s language pack from your disc' % name, flush=True)
    kit = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'translation-kit')
    sys.path.insert(0, kit)
    without_pillow()
    import make_translation_pack
    tmp = tempfile.mkdtemp(prefix='.language-', dir=os.path.dirname(install))
    try:
        sys.argv = ['make_translation_pack.py', disc, os.path.join(folder, 'text.po'), code, tmp]
        make_translation_pack.main()
        if not os.path.isdir(os.path.join(tmp, code, 'files')):
            sys.exit('error: the translation built no files')
        n = put_pictures(disc, folder, os.path.join(tmp, code))
        if n:
            print('%d pictures in %s' % (n, name), flush=True)
        with open(os.path.join(tmp, code, '.release'), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'file': os.path.basename(folder.rstrip('/\\')), 'md5': md5}, f, indent=2, ensure_ascii=False)
        if os.path.isdir(install):
            shutil.rmtree(install)
        os.replace(os.path.join(tmp, code), install)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('Installed %s in %s.' % (name, install), flush=True)


def main():
    if len(sys.argv) > 3 and sys.argv[3] == '--build':
        return build(sys.argv[1], sys.argv[2], *sys.argv[4:7])
    code, name, url, md5, size = sys.argv[1:6]
    check_code(code)
    install = os.path.join('mods', 'languages', code)
    os.makedirs(os.path.dirname(install), exist_ok=True)
    print('Downloading Super Mario Sunshine language packs (%s)' % name, flush=True)
    print('  from %s' % url, flush=True)
    tmp = tempfile.mkdtemp(prefix='.language-', dir=os.path.dirname(install))
    try:
        archive = os.path.join(tmp, 'pack.zip')
        req = urllib.request.Request(url, headers={'User-Agent': 'SMS Launcher language installer'})
        h = hashlib.md5()
        with urllib.request.urlopen(req) as r, open(archive, 'wb') as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != md5:
            sys.exit('error: the download does not match the expected release (MD5 %s, expected %s)'
                     % (h.hexdigest(), md5))
        with zipfile.ZipFile(archive) as z:
            names = [n for n in z.namelist() if not n.endswith('/')]
            if not names or any(not n.startswith(code + '/files/') or '..' in n.split('/') for n in names):
                sys.exit('error: the archive is not laid out as expected (%s/files/...)' % code)
            z.extractall(tmp)
        with open(os.path.join(tmp, code, '.release'), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'file': os.path.basename(url), 'md5': md5}, f, indent=2, ensure_ascii=False)
        if os.path.isdir(install):
            shutil.rmtree(install)
        os.replace(os.path.join(tmp, code), install)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('Installed %s in %s.' % (name, install), flush=True)


if __name__ == '__main__':
    main()
