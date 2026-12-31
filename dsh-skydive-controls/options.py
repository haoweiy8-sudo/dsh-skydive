"""Which options every step knows. One that a step does not know is refused before anything is done.

Without this, "track":true or a misspelt "wher" would simply be left out: the step would answer as if all was well, and the
user would get something else than what was asked for. test_options.py reads the code of the steps and compares it with this
list, so the two cannot drift apart.
"""
import difflib

from com import OfficeError

_TABLE = 'book sheet range table '  # which table a step works on
_WHERE = 'where match any '
_NEW = 'to new_sheet '  # where the result goes
_MAILS = 'folder files file path from subject text contains after before unread has_attachments '
_FILES = 'files from file folder path name match type ext kind after before deep '

STEPS = {
    'excel': {
        'new': 'sheet',
        'open': 'path file text name sheet book new again page',
        'import': 'path file text name sheet book new again page',
        'invoices': _FILES + 'to new_sheet buyer book',
        'save': 'path as file book',
        'export': 'as path file sheet range chart book',
        'look': _TABLE,
        'read': _TABLE + _WHERE + 'columns rows from',
        'find': 'find text sheet book',
        'calc': 'formula text sheet book',
        'check': 'sheet book',
        'write': 'rows data values value cells cell at range header sheet new_sheet overwrite book',
        'column': _TABLE + 'name column formula format overwrite',
        'sort': _TABLE + 'by col column order',
        'replace': _TABLE + 'find old with new replace columns col column whole',
        'clear': 'range sheet book',
        'delete': _TABLE + _WHERE + 'rows row columns col column chart',
        'format': 'book sheet range columns col column number number_format bold italic size color fill wrap align width height '
                  'border fit merge highlight fill_with dropdown header freeze as_table',
        'undo': '',
        'filter': _TABLE + _WHERE + _NEW + 'columns sort top in_place',
        'clean': _TABLE + _NEW + 'key fill duplicates drop_missing',
        'join': _TABLE + _NEW + 'with right other on right_on take columns keep fuzzy',
        'reconcile': _TABLE + _NEW + 'with right other on right_on amount right_amount date right_date name right_name days within many',
        'match': _TABLE + _NEW + 'with right other on right_on apply',
        'budget': _TABLE + _WHERE + _NEW + 'with right other rows by plan actual limit good sort',
        'reasons': _TABLE + _WHERE + _NEW + 'value by from until date col quantity',
        'forecast': _TABLE + _WHERE + _NEW + 'value date x by periods ahead complete',
        'anomalies': _TABLE + _NEW + 'values value by date name number days',
        'compare': _TABLE + _NEW + 'with right other on columns',
        'combine': _NEW + 'files folder pattern sheets sheet book',
        'summary': _TABLE + _WHERE + _NEW + 'rows by group cols columns values value y share growth yoy running ratios calc sort top '
                                            'per others total',
        'pivot': _TABLE + _NEW + 'rows by cols filters values value slicers title',
        'chart': _TABLE + _WHERE + 'kind type chart x rows category y values value by cols on to new_sheet at width height title '
                                   'top sort bins labels legend trend change name series',
        'relation': _TABLE + _WHERE + _NEW + 'edges nodes from target to_column and label weight kind layout links title directed',
        'analyze': _TABLE + _NEW + 'values value y by rows title clean duplicates',
        'query': _NEW + 'sql query tables book',
        'unpivot': _TABLE + _NEW + 'columns keep names value',
        'spread': _TABLE + _NEW + 'rows cols value values',
        'split': _TABLE + _WHERE + 'by into to name columns',
        'form': _NEW + 'path template sheet book values fields from rows map each name where match any overwrite'},
    'word': {
        'save': 'path as file',
        'open': 'path file text',
        'look': 'file',
        'read': 'file under heading table start',
        'new': 'title text content blocks path style toc font numbers template values',
        'add': 'text content blocks under after file track',
        'replace': 'find old with to pairs map file track',
        'table': 'table cells rows file track',
        'changes': 'accept reject file',
        'comment': 'on find text comments reply done file',
        'compare': 'path old with new to formatting keep_changes',
        'page': 'header footer logo margins landscape align first file',
        'format': 'like template reset file',
        'update': 'book sheet track file',
        'fill': 'template path rows sheet range table where match any name to as',
        'export': 'path to file',
        'undo': ''},
    'slides': {
        'save': 'path as file',
        'open': 'path file text',
        'look': 'file',
        'read': 'file slide',
        'new': 'title subtitle slides content text path color font template',
        'chart': 'slide chart x y values series sheet range book file where match any top title kind legend labels',
        'update': 'book sheet file',
        'add': 'slides content text at file',
        'replace': 'find old with to pairs map file',
        'delete': 'slides slide file',
        'export': 'path to as file',
        'undo': ''},
    'files': {
        'list': 'folder path name match type ext kind after before deep sort start',
        'find': 'folder path name match text contains type ext kind after before',
        'read': _FILES + 'contains find start',
        'write': 'path file text content append',
        'folder': 'path folder folders name sub',
        'copy': _FILES + 'to target',
        'move': _FILES + 'to target',
        'rename': _FILES + 'to pattern find replace with by map names start sort preview',
        'sort': _FILES + 'by rules preview',
        'duplicates': _FILES + 'delete',
        'zip': _FILES + 'to as',
        'unzip': 'path file files to',
        'open': 'path file files folder',
        'delete': _FILES,
        'undo': 'step'},
    'mail': {
        'look': '',
        'list': _MAILS + 'limit',
        'read': _MAILS + 'mail mails start limit',
        'save': _MAILS + 'mail mails to match type name limit',
        'table': _MAILS + 'mail mails what fields columns sheet to limit',
        'reply': 'mail file path text body to cc subject all attach attachments show save_as',
        'forward': 'mail file path text body to cc subject attach attachments show save_as',
        'new': 'to cc subject text body attach attachments show save_as',
        'edit': 'draft mail to cc subject text attach attachments',
        'send': 'draft mail'},
    'grab': {'': 'what window into to sheet table contains start'},
    'flow': {'save': 'name text', 'run': 'name text files file path', 'list': '', 'show': 'name text', 'delete': 'name text'}}
_FREE = {'verb', 'op', 'action', 'do', 'steps', 'reason', 'note', 'why'}  # the name of the step, and words that ask for nothing


def known(kind, step):
    """The options of a step, or None when nothing is known about it."""
    there = STEPS.get(kind, {}).get(step)
    return None if there is None else there.split()


def check(kind, step, args):
    there = known(kind, step)
    if there is None:
        return
    lost = [str(k) for k, v in args.items() if k not in there and k not in _FREE and v is not None and v is not False and v != '']
    if not lost:
        return
    near = {k: found[0] for k in lost if (found := difflib.get_close_matches(k.lower(), there, 1, .72))}
    raise OfficeError(f'{", ".join(chr(34) + k + chr(34) for k in lost)} is not possible in "{step or kind}", so nothing was done'
                      + (f'. Did you mean {", ".join(chr(34) + v + chr(34) for v in near.values())}?' if near else '')
                      + (f'. Its options: {", ".join(dict.fromkeys(there))}' if there else '. It has no options')
                      + '. If the user asked for exactly this, do it another way or say openly that it cannot be done; never leave it out without a word')
