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


def put_pictures(disc, folder, out):
    """Each pictures/<archive>/<file>.svtx as that archive's .bti, the disc's own
    header (wrap, filters) with this picture's format, size and texels."""
    import struct
    from make_language_packs import Disc, Rarc, yaz0_decode
    root = os.path.join(folder, 'pictures')
    if not os.path.isdir(root):
        return 0
    us, cache, done = Disc(disc), {}, 0
    for base, _, names in os.walk(root):
        for n in sorted(names):
            if not n.endswith('.svtx'):
                continue
            rel = os.path.relpath(os.path.join(base, n), root).replace(os.sep, '/')
            arc, _, member = rel.partition('.szs/')
            arc, member = '/' + arc + '.szs', '/' + member[:-5] + '.bti'
            with open(os.path.join(base, n), 'rb') as f:
                data = f.read()
            if data[:4] != b'SVTX':
                sys.exit('error: %s is not a picture' % rel)
            fmt, w, h = struct.unpack('>BHH', data[4:9])
            if arc not in cache:
                cache[arc] = Rarc(yaz0_decode(us.read(arc)))
            old = cache[arc].get(member)
            if old[0] != fmt or old[8]:
                print('  %s%s: not the picture expected, kept' % (arc, member), flush=True)
                continue
            head = bytearray(old[:0x20])
            struct.pack_into('>HH', head, 2, w, h)
            head[0x10] = 0          # no mipmaps
            head[0x17] = 0          # max LOD
            head[0x18] = 1          # one image
            struct.pack_into('>I', head, 0x1C, 0x20)
            path = os.path.join(out, 'files', arc.strip('/'), member.strip('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(bytes(head) + data[9:])
            done += 1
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
