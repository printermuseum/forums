import json,glob,collections
T=[json.load(open(f)) for f in glob.glob('conceptforge/forum/topics/*.json')]
F=json.load(open('conceptforge/forum/forum.json'))
for b in F['boards']:
    m=[t for t in T if t['board']==b['id']]
    if m: print(b['name'],b['id'],len(m),sum(len(t['posts']) for t in m),sum(len(t['posts'])+t['missing']['count'] for t in m))
print('empty',sum(not t['posts'] for t in T),'complete',sum(not t['missing']['count'] for t in T),'of',len(T))
with open('conceptforge/missing.tsv','w') as o:
    o.write('topic\tboard\ttitle\tposts_held\tposts_missing\tknown_missing_post_ids\n')
    names={b['id']:b['name'] for b in F['boards']}
    for t in sorted(T,key=lambda t:t['id']):
        if t['missing']['count']: o.write(f"{t['id']}\t{names[t['board']]}\t{t['title']}\t{len(t['posts'])}\t{t['missing']['count']}\t{','.join(map(str,t['missing']['ids']))}\n")
