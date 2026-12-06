"""Text files are UTF-8 on every system: a Windows locale (cp1252, cp1251) must never decide how a book or a setting is read."""
import ast,unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent

def implicit_encoding(path):
    """Calls that read or write text with the system code page: open() in text mode, Path.read_text(), Path.write_text(text)."""
    found=[]
    for n in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if not isinstance(n,ast.Call) or any(k.arg in ('encoding',None) for k in n.keywords):continue
        f=n.func;name=f.attr if isinstance(f,ast.Attribute) else getattr(f,'id','')
        mode=n.args[1].value if len(n.args)>1 and isinstance(n.args[1],ast.Constant) else next((k.value.value for k in n.keywords if k.arg=='mode' and isinstance(k.value,ast.Constant)),'r' if len(n.args)<2 else 'b')
        if name=='read_text' and not n.args or name=='write_text' and len(n.args)==1 or name=='open' and isinstance(f,ast.Name) and 'b' not in str(mode):
            found.append(f'{path.relative_to(ROOT)}:{n.lineno}')
    return found

class TextEncodingTests(unittest.TestCase):
    def test_every_text_read_and_write_names_utf8(self):
        files=[p for folder in ('bookbridge','tests','extensions') for p in (ROOT/folder).rglob('*.py')]
        self.assertTrue(files)
        self.assertEqual([hit for p in files for hit in implicit_encoding(p)],[])

if __name__=='__main__':unittest.main()
