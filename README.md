# 财经日历自动生成器

自动抓取国内外重要经济数据发布时间、央行会议、政治事件，生成 iCal 日历文件供手机订阅。

## 覆盖事件

### 中国市场
- 中央经济工作会议、两会、政治局会议
- CPI、PPI、PMI、GDP、社融/M2、进出口、社消零售总额
- LPR报价日、MLF操作日
- 国债/地方债发行

### 海外市场
- FOMC利率决议、会议纪要
- ECB/BOE/BOJ利率决议
- 美国CPI、PPI、PCE、非农、GDP、ISM PMI
- OPEC+会议
- 加密货币相关事件

## 使用方式

1. Fork 此仓库
2. 启用 GitHub Actions（仓库 Settings → Actions → Allow）
3. 启用 GitHub Pages（Settings → Pages → Source: GitHub Actions）
4. 手机日历添加订阅 URL：`https://你的用户名.github.io/financial-calendar/calendar.ics`