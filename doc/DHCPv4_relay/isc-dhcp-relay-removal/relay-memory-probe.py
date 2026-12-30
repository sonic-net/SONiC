#!/usr/bin/env python3
"""Measure idle relay RSS/PSS inside a fresh, isolated probe container.

Requires --network none, NET_ADMIN/NET_RAW, the relay image's Python Redis
module, and a private Redis instance at 127.0.0.1:6379 and
/var/run/redis/redis.sock. Mount an empty output directory at /probe-output.
Start Redis separately inside that same container network namespace.
The image's database_config.json must point to these private endpoints.

The probe creates interfaces and clears its private Redis databases.
It refuses to run when interfaces other than loopback already exist.
Never run this against a switch, shared container or production Redis.
"""

from pathlib import Path

if {p.name for p in Path('/sys/class/net').iterdir()} != {'lo'}:
    raise SystemExit('A fresh --network none container is required')
if not Path('/probe-output').is_dir():
    raise SystemExit('Mount a private output directory at /probe-output')

import json, pathlib, subprocess, time, socket, threading
import redis
out=[]
syslog=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
pathlib.Path('/dev/log').unlink(missing_ok=True)
syslog.bind('/dev/log')
syslog.settimeout(.2)
messages=[]
def read_log():
    while True:
        try: messages.append(syslog.recv(65536).decode(errors='replace'))
        except socket.timeout: pass
threading.Thread(target=read_log,daemon=True).start()
def cmd(*args):
    return subprocess.run(args,check=True,capture_output=True,text=True).stdout
clients={n:redis.Redis(unix_socket_path='/var/run/redis/redis.sock',db=n) for n in (2,3,4,6)}
cmd('ip','link','set','lo','up')
cmd('ip','link','add','Ethernet0','type','dummy')
cmd('ip','addr','add','198.51.100.1/24','dev','Ethernet0')
cmd('ip','link','set','Ethernet0','up')
for count in (1,8,32):
    for v in range(count):
        name='Vlan'+str(1000+v)
        if v>= (0 if count==1 else 1 if count==8 else 8):
            cmd('ip','link','add',name,'type','bridge')
            cmd('ip','addr','add',f'10.0.{v}.1/24','dev',name)
            cmd('ip','link','set',name,'up')
            port='Ethernet'+str(v+1)
            cmd('ip','link','add',port,'type','dummy')
            cmd('ip','link','set',port,'master',name)
            cmd('ip','link','set',port,'up')
    for mode in ('isc','sonic'):
        for c in clients.values(): c.flushdb()
        cfg=clients[4]
        cfg.hset('DEVICE_METADATA|localhost',mapping={'hostname':'hld-probe','type':'ToRRouter','deployment_id':'1','mac':'02:00:00:00:00:01','has_sonic_dhcpv4_relay':str(mode=='sonic')})
        cfg.hset('PORT|Ethernet0',mapping={'alias':'etp1'})
        cfg.hset('FEATURE|dhcp_server',mapping={'state':'disabled'})
        cfg.hset('INTERFACE|Ethernet0',mapping={'NULL':'NULL'})
        cfg.hset('INTERFACE|Ethernet0|198.51.100.1/24',mapping={'NULL':'NULL'})
        for v in range(count):
            name='Vlan'+str(1000+v)
            cfg.hset('VLAN|'+name,mapping={'vlanid':str(1000+v)})
            cfg.hset('PORT|Ethernet'+str(v+1),mapping={'alias':'etp'+str(v+2)})
            cfg.hset('VLAN_MEMBER|'+name+'|Ethernet'+str(v+1),mapping={'tagging_mode':'untagged'})
            cfg.hset('VLAN_INTERFACE|'+name,mapping={'NULL':'NULL'})
            cfg.hset(f'VLAN_INTERFACE|{name}|10.0.{v}.1/24',mapping={'NULL':'NULL'})
            cfg.hset('DHCPV4_RELAY|'+name,mapping={'dhcpv4_servers@':'198.51.100.2','max_hop_count':'10','agent_relay_mode':'discard'})
        cfg.set('CONFIG_DB_INITIALIZED','1')
        args=[['/usr/sbin/dhcp4relay']] if mode=='sonic' else [['/usr/sbin/dhcrelay','-d','-q','-a','-m','discard','-id','Vlan'+str(1000+v),'-iu','Ethernet0','198.51.100.2'] for v in range(count)]
        messages.clear()
        processes=[]
        log=pathlib.Path(f'/tmp/{mode}-{count}.log')
        try:
            with log.open('w') as f:
                for a in args: processes.append(subprocess.Popen(a,stdout=f,stderr=subprocess.STDOUT))
                time.sleep(4)
                if any(p.poll() is not None for p in processes):
                    raise RuntimeError(str(args)+'\n'+log.read_text())
                if mode=='sonic':
                    expected='Loading initial DHCPV4_RELAY snapshot: '+str(count)+' entries'
                    if not any(expected in m for m in messages):
                        raise RuntimeError('No startup snapshot evidence: '+repr(messages))
                pathlib.Path('/probe-output/'+mode+'-'+str(count)+'-syslog.txt').write_text('\n'.join(messages))
                samples=[]
                for _ in range(3):
                    values={'Rss':0,'Pss':0}
                    for p in processes:
                        for line in pathlib.Path(f'/proc/{p.pid}/smaps_rollup').read_text().splitlines():
                            key=line.split(':')[0]
                            if key in values: values[key]+=int(line.split()[1])
                    samples.append(values); time.sleep(0.5)
                out.append({'mode':mode,'vlans':count,'processes':len(processes),'median_rss_kib':sorted(x['Rss'] for x in samples)[1],'median_pss_kib':sorted(x['Pss'] for x in samples)[1]})
                print(json.dumps(out[-1]),flush=True)
        finally:
            for p in processes:
                if p.poll() is None: p.terminate()
            for p in processes:
                try: p.wait(timeout=3)
                except subprocess.TimeoutExpired: p.kill(); p.wait()
print(json.dumps({'results':out}),flush=True)
