-- 팀 이름이 바뀌어도(구단 매각·스폰서 변경) 같은 공급업체 ID면 같은 팀이다. 화면에는 가장 최근 경기의 이름을 보여 준다.
ALTER TABLE team ADD COLUMN name_as_of date;
