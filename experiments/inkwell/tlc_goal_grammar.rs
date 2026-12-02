//! Experimental finite-state decoder for TLC's fixed goal protocol.
//! This constrains syntax, not semantics or permission. The engine still
//! validates every proposed operation against the latest request/world.
//! Ordered fields are deliberately narrow; no generic JSON-schema support.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum State {
    Start,
    Literal(&'static [u8], usize, Next),
    Kind, SpeechStart, EmotionStart, GoalsStart, GoalStart, ActionStart,
    TargetStart, ArgumentStart,
    AfterGoal, End, Done,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum Next { Kind, Speech, Emotion, Goals, Action, Target, Argument, AfterGoal }
const KINDS: &[&[u8]] = &[b"action", b"conversation", b"clarify"];
const EMOTIONS: &[&[u8]] = &[b"afraid",b"cautious",b"curious",b"calm"];
const ACTIONS: &[&[u8]] = &[b"move_to",b"inspect",b"take",b"use",b"enter_code",b"survey",b"experiment"];
const TARGETS: &[&[u8]] = &[b"flashlight",b"breaker_box",b"exit_door",b"keypad",b"maintenance_note",b"desk",b"wall",b"floor",b"ceiling",b"room"];
// Enum choices share prefixes. Store the set of still-possible options in a
// bitmask (u16), not the first matching option.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum Choice { Kind, Emotion, Action, Target }
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum Mode {
    Fixed(State), Enum(Choice,u16,usize),
    String(bool), Escape(bool), Unicode(bool,u8),
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct GoalGrammar {
    mode: Mode, action_kind: bool, count: u8,
}
fn ws(b:u8)->bool { matches!(b,b' '|b'\t'|b'\n'|b'\r') }
impl Default for GoalGrammar {
    fn default()->Self { Self{mode:Mode::Fixed(State::Start),action_kind:false,count:0} }
}
impl GoalGrammar {
    pub fn complete(&self)->bool { self.mode==Mode::Fixed(State::Done) }
    fn literal(&mut self,s:&'static [u8],next:Next) { self.mode=Mode::Fixed(State::Literal(s,0,next)); }
    fn choose(&mut self,c:Choice,n:usize) { self.mode=Mode::Enum(c,(1u16<<n)-1,0); }
    fn after_literal(&mut self,next:Next) {
        self.mode=match next {
            Next::Kind => Mode::Fixed(State::Kind),
            Next::Speech=>Mode::Fixed(State::SpeechStart),
            Next::Emotion=>Mode::Fixed(State::EmotionStart),
            Next::Goals=>Mode::Fixed(State::GoalsStart),
            Next::Action=>Mode::Fixed(State::ActionStart),
            Next::Target=>Mode::Fixed(State::TargetStart),
            Next::Argument=>Mode::Fixed(State::ArgumentStart),
            Next::AfterGoal=>Mode::Fixed(State::AfterGoal),
        };
    }
    fn byte(&mut self,b:u8)->bool {
        use State::*;
        match self.mode {
            Mode::Fixed(Start)=> { if ws(b) {return true;} if b!=b'{' {return false;} self.literal(b"\"kind\":",Next::Kind); },
            Mode::Fixed(Literal(s,i,next)) => {
                // Permit whitespace before a field name or punctuation, not inside keys.
                if i==0 && ws(b) { return true; }
                if b!=s[i] {return false;}
                if i+1==s.len() {self.after_literal(next);} else {self.mode=Mode::Fixed(Literal(s,i+1,next));}
            },
            Mode::Fixed(Kind)|Mode::Fixed(EmotionStart)|Mode::Fixed(ActionStart)|Mode::Fixed(TargetStart)=>{
                if ws(b) {return true;}
                if b!=b'"' {return false;}
                match self.mode {
                    Mode::Fixed(Kind)=>self.choose(Choice::Kind,KINDS.len()),
                    Mode::Fixed(EmotionStart)=>self.choose(Choice::Emotion,EMOTIONS.len()),
                    Mode::Fixed(ActionStart)=>self.choose(Choice::Action,ACTIONS.len()),
                    _=>self.choose(Choice::Target,TARGETS.len()),
                }
            },
            Mode::Enum(choice,mask,pos)=>{
                let values=match choice { Choice::Kind=>KINDS,Choice::Emotion=>EMOTIONS,Choice::Action=>ACTIONS,Choice::Target=>TARGETS };
                if b==b'"' {
                    let Some(i)=values.iter().enumerate().position(|(i,v)|mask&(1<<i)!=0 && v.len()==pos) else {return false;};
                    match choice {
                        Choice::Kind=>{self.action_kind=i==0;self.literal(b",\"speech\":",Next::Speech);},
                        Choice::Emotion=>self.literal(b",\"goals\":[",Next::Goals),
                        Choice::Action=>self.literal(b",\"target\":",Next::Target),
                        Choice::Target=>self.literal(b",\"argument\":",Next::Argument),
                    }
                } else {
                    let mut new_mask=0;
                    for (i,v) in values.iter().enumerate() {
                        if mask&(1<<i)!=0 && v.get(pos)==Some(&b) {new_mask|=1<<i;}
                    }
                    if new_mask==0 {return false;}
                    self.mode=Mode::Enum(choice,new_mask,pos+1);
                }
            },
            Mode::Fixed(SpeechStart)|Mode::Fixed(ArgumentStart)=>{
                if ws(b) {return true;}
                if b!=b'"' {return false;}
                self.mode=Mode::String(self.mode==Mode::Fixed(ArgumentStart));
            },
            Mode::String(arg)=>{
                if b==b'"' {
                    if arg { self.literal(b"}",Next::AfterGoal); }
                    else { self.literal(b",\"emotion\":",Next::Emotion); }
                } else if b==b'\\' {self.mode=Mode::Escape(arg);}
                else if b<0x20 {return false;}
                // UTF-8 continuation bytes may cross token boundaries; final JSON
                // parsing in the client verifies the complete Unicode string.
            },
            Mode::Escape(arg)=>{
                if b==b'u' {self.mode=Mode::Unicode(arg,4);}
                else if matches!(b,b'"'|b'\\'|b'/'|b'b'|b'f'|b'n'|b'r'|b't') {self.mode=Mode::String(arg);}
                else {return false;}
            },
            Mode::Unicode(arg,n)=>{
                if !b.is_ascii_hexdigit(){return false;}
                self.mode=if n==1 {Mode::String(arg)} else {Mode::Unicode(arg,n-1)};
            },
            Mode::Fixed(GoalsStart)|Mode::Fixed(GoalStart)=>{
                if ws(b){return true;}
                if b==b']' && self.mode==Mode::Fixed(GoalsStart) && !self.action_kind {
                    self.mode=Mode::Fixed(End);
                } else if b==b'{' && self.action_kind && self.count<5 {
                    self.count+=1;self.literal(b"\"action\":",Next::Action);
                } else {return false;}
            },
            Mode::Fixed(AfterGoal)=>{
                if ws(b){return true;}
                if b==b']' {self.mode=Mode::Fixed(End);}
                else if b==b',' && self.count<5 {self.mode=Mode::Fixed(GoalStart);}
                else {return false;}
            },
            Mode::Fixed(End)=>{
                if ws(b){return true;} if b!=b'}'{return false;} self.mode=Mode::Fixed(Done);
            },
            Mode::Fixed(Done)=>return ws(b),
            _=>return false,
        }
        true
    }
    pub fn advance(&self,bytes:&[u8])->Option<Self> {
        if bytes.is_empty(){return None;}
        let mut next=*self;
        for &b in bytes {if !next.byte(b){return None;}}
        Some(next)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn accepts(s:&str)->bool {GoalGrammar::default().advance(s.as_bytes()).is_some_and(|g|g.complete())}
    #[test] fn accepts_conversation_and_compound() {
        assert!(accepts(r#"{"kind":"conversation","speech":"I hear you. \"Yes\"","emotion":"cautious","goals":[]}"#));
        assert!(accepts(r#"{"kind":"action","speech":"I'll try.","emotion":"afraid","goals":[{"action":"take","target":"flashlight","argument":""},{"action":"use","target":"flashlight","argument":"on"}]}"#));
        assert!(accepts(r#"{"kind":"clarify","speech":"café \u2603","emotion":"curious","goals":[]}"#));
    }
    #[test] fn rejects_bad_structure() {
        for s in [r#"I hear you"#,r#"{"kind":"action","speech":"Yes","emotion":"calm","goals":[]}"#,
            r#"{"kind":"conversation","speech":"Yes","emotion":"calm","goals":[{"action":"take","target":"flashlight","argument":""}]}"#,
            r#"{"kind":"action","speech":"Yes","emotion":"calm","goals":[{"action":"take","target":"radio","argument":""}]}"#,
            r#"{"kind":"clarify","speech":"\q","emotion":"calm","goals":[]}"#,
            r#"{"kind":"clarify","speech":"Yes","emotion":"calm","goals":[]} trailing"#] {assert!(!accepts(s),"{s}");}
    }
    #[test] fn token_boundaries_and_early_eos() {
        let input=r#"{"kind":"conversation","speech":"Hello!","emotion":"calm","goals":[]}"#;
        let mut g=GoalGrammar::default();
        for (i,b) in input.bytes().enumerate(){
            assert!(!g.complete(),"{i}");g=g.advance(&[b]).unwrap();
        }
        assert!(g.complete());
        assert!(g.advance(b"garbage").is_none());
    }
    #[test] fn max_goals_and_no_trailing_comma(){
        let goal=r#"{"action":"take","target":"flashlight","argument":""}"#;
        for n in 1..=6{
            let s=format!(r#"{{"kind":"action","speech":"Okay","emotion":"calm","goals":[{}]}}"#,vec![goal;n].join(","));
            assert_eq!(accepts(&s),n<=5);
        }
        let s=format!(r#"{{"kind":"action","speech":"Okay","emotion":"calm","goals":[{goal},]}}"#);
        assert!(!accepts(&s));
    }
}
