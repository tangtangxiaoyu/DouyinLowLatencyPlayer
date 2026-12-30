"""Compare default vs single-thread decoder arrival for identical live PTS.

Usage: python tools/compare_decoders.py ROOM_ID output.json [seconds]
This tool does not measure broadcaster-to-viewer latency.
"""
from pathlib import Path
import json,multiprocessing as mp,os,statistics,sys,time
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

def reader(url,threads,start,messages,seconds):
    os.environ['OPENCV_FFMPEG_CAPTURE_OPTIONS']='fflags;nobuffer|flags;low_delay|analyzeduration;100000|probesize;131072'
    os.environ['OPENCV_LOG_LEVEL']='SILENT'
    import cv2
    cv2.setNumThreads(2)
    start.wait()
    params=[cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,8000,cv2.CAP_PROP_READ_TIMEOUT_MSEC,5000]
    if threads:
        params += [cv2.CAP_PROP_N_THREADS,threads]
    capture=cv2.VideoCapture(url,cv2.CAP_FFMPEG,params)
    result={'requested_threads':threads,'actual_threads':capture.get(cv2.CAP_PROP_N_THREADS),'frames':[]}
    try:
        until=time.monotonic()+seconds
        while capture.isOpened() and time.monotonic()<until:
            ok,frame=capture.read()
            if not ok:
                break
            result['frames'].append([capture.get(cv2.CAP_PROP_PTS),time.monotonic()])
    finally:
        capture.release()
        messages.put(result)

if __name__=='__main__':
    from resolver import normalize_input,resolve
    target=normalize_input(sys.argv[1])
    room=resolve(target)
    seconds=float(sys.argv[3]) if len(sys.argv)>3 else 20
    ctx=mp.get_context('spawn')
    start=ctx.Event();messages=ctx.Queue()
    jobs=[ctx.Process(target=reader,args=(room.stream_url,n,start,messages,seconds)) for n in [0,1]]
    try:
        for process in jobs:process.start()
        start.set()
        results=sorted([messages.get(timeout=seconds+20) for _ in jobs],key=lambda r:r['requested_threads'])
    finally:
        for process in jobs:
            process.join(timeout=1)
            if process.is_alive():process.terminate();process.join()
    old,new=results
    a,b=dict(old['frames']),dict(new['frames'])
    common=sorted(a.keys() & b.keys())
    # Discard the first three seconds of matched frames to exclude startup bursts.
    deltas=[a[p]-b[p] for p in common[90:]]
    if not deltas:
        raise SystemExit('Not enough identical PTS frames. Retry a currently live room.')
    ordered=sorted(deltas)
    summary={'room_id':target.value,'matched_frames':len(common),
             'steady_samples':len(deltas),'default_threads':old['actual_threads'],
             'single_threads':new['actual_threads'],
             'median_lead_seconds':statistics.median(deltas),
             'p10_seconds':ordered[len(ordered)//10],
             'p90_seconds':ordered[9*len(ordered)//10],
             'measurement':'default arrival minus single-thread arrival, identical stream and PTS; includes per-connection network variation'}
    Path(sys.argv[2]).write_text(json.dumps({'summary':summary,'results':results},indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))
