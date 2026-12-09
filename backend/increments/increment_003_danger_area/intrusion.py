import math


def validate_polygon(points):
    if len(points) < 3 or len(set(map(tuple, points))) != len(points):
        raise ValueError('Need at least three distinct vertices')
    if any(len(p) != 2 or not all(math.isfinite(v) and 0 <= v <= 1 for v in p) for p in points):
        raise ValueError('Coordinates must be finite normalized pairs')
    def cross(a,b,c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def intersects(a,b,c,d):
        def on(a,b,p):
            return abs(cross(a,b,p)) < 1e-10 and min(a[0],b[0]) <= p[0] <= max(a[0],b[0]) and min(a[1],b[1]) <= p[1] <= max(a[1],b[1])
        return (cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0) or any((on(a,b,c),on(a,b,d),on(c,d,a),on(c,d,b)))
    n=len(points)
    for i in range(n):
        for j in range(i+1,n):
            if j == i+1 or (i==0 and j==n-1): continue
            if intersects(points[i],points[(i+1)%n],points[j],points[(j+1)%n]):
                raise ValueError('Polygon edges intersect')
    area=abs(sum(points[i][0]*points[(i+1)%n][1]-points[(i+1)%n][0]*points[i][1] for i in range(n)))/2
    if area < 1e-6: raise ValueError('Polygon has zero area')


class AlarmState:
    def __init__(self, confirm=.5, recover=1., lost=1., cooldown=3.):
        self.confirm,self.recover,self.lost,self.cooldown=confirm,recover,lost,cooldown
        self.states={}
        self.last_alarm={}

    def update(self, now, observations):
        # observations: {(region_id, track_id): inside}; absent tracks get a leak grace.
        events=[]
        for key, inside in observations.items():
            state=self.states.setdefault(key,dict(since=None,out=None,last=now,active=False))
            if now-state['last'] > self.lost:
                state.update(since=None,out=None,active=False)
            state['last']=now
            if inside:
                state['out']=None
                if state['since'] is None: state['since']=now
                if not state['active'] and now-state['since'] >= self.confirm:
                    state['active']=True
                    region=key[0]
                    if now-self.last_alarm.get(region,-1e10) >= self.cooldown:
                        events.append(key)
                        self.last_alarm[region]=now
            else:
                state['since']=None
                if state['out'] is None: state['out']=now
                if now-state['out'] >= self.recover: state['active']=False
        for key in list(self.states):
            if now-self.states[key]['last'] > self.lost: del self.states[key]
        return events, {k for k,s in self.states.items() if s['active']}
