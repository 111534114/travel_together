import fs from 'node:fs/promises';
import { Workbook, SpreadsheetFile } from 'file:///C:/Users/WH/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs';

const outputDir = 'C:/Users/WH/Desktop/travel_together/outputs/2026-11-29-system-test-plan';
const cases = [
  ['環境準備','所有角色','網站啟動','啟動 Flask，開啟 http://127.0.0.1:5000/visitor，確認資料庫可連線。','訪客首頁可載入，沒有伺服器錯誤。','準備測試資料庫或備份'],
  ['環境準備','所有角色','測試帳號','準備會員 A（主揪）、會員 B（參加者）、會員 C（協作）、旅遊內容管理員、系統管理員，分開瀏覽器工作階段登入。','五種帳號都可登入，工作階段不互相覆蓋。','測試專用帳號'],
  ['訪客','訪客','訪客側邊選單','依序開啟首頁、公開行程、目的地天氣、探索景點、探索餐廳、探索住宿、旅遊相簿、公告事項。','頁面均可開啟；有資料時文字與圖片正常顯示。','無'],
  ['訪客','訪客','探索景點／餐廳／住宿','輸入關鍵字搜尋，開啟一筆詳細資料，點地圖連結。','結果符合條件；詳細資料與地圖目標正確。','至少各一筆資料'],
  ['訪客','訪客','公開行程','從清單進入公開行程詳情並查看行程明細。','可查看內容；不出現申請加入公開行程的表單。','一筆已公開行程'],
  ['訪客','訪客','尋找旅伴','未登入時點選尋找旅伴或其他會員專用操作。','轉至登入或顯示登入提示，不能越權。','登出狀態'],
  ['帳號','新會員','註冊','用新的測試信箱註冊；登出後用新帳密登入。','可註冊與重新登入；資料重新整理後仍存在。','未使用的測試信箱'],
  ['帳號','會員','登入','分別輸入正確與錯誤密碼。','正確可登入；錯誤顯示提示且不建立登入狀態。','已建立測試帳號'],
  ['帳號','會員','忘記密碼','輸入測試信箱，收信、開啟重設連結並設定新密碼。','收到郵件；新密碼可登入，舊密碼失效。','SMTP 已設定；可收信信箱'],
  ['帳號','會員','Google／LINE 登入','分別完成 Google 與 LINE 登入，再重新進入網站。','已設定的服務可登入相同帳號，不重複建立錯誤帳號。','OAuth 設定完成'],
  ['會員旅程','會員 A','我的旅程','新增未來旅程，填標題、目的地、日期與人數，儲存並重新整理。','旅程出現在清單，內容與輸入一致。','會員 A 已登入'],
  ['會員旅程','會員 A','旅程詳情：每日行程','新增、編輯、刪除每日項目，調整時間與內容。','操作成功，重新整理後資料仍正確。','一筆測試旅程'],
  ['會員旅程','會員 A','旅程詳情：排序','拖曳項目於同日與不同日之間排序；測試空白日期。','項目落在指定日期與位置，順序保持。','多日測試旅程'],
  ['會員旅程','會員 A','旅程詳情：熱門景點','從右側熱門景點加入指定日期。','景點進入正確日期，可再編輯。','目的地有景點資料'],
  ['會員旅程','會員 A','住宿與預算','新增住宿與預算，修改後重新整理。','住宿資訊及預算正確保存。','一筆測試旅程'],
  ['會員旅程','會員 A、B','預算／分帳','記錄一筆花費並分配給團員，查看每人應付金額。','總額與各成員分攤金額相符。','B 已加入旅程'],
  ['會員旅程','會員 A、B','提案投票','A 新增行程提案，B 投票，兩個帳號重新整理。','票數及狀態一致，提案留言可見。','A、B 同一旅程'],
  ['會員旅程','會員 A、B','邀請旅伴','A 邀請 B；B 接受邀請後再由 A 設定查看或共同編輯。','接受後可進入旅程；操作權限符合設定。','A、B 測試帳號'],
  ['會員旅程','會員 C','權限限制','讓 C 僅有查看權，嘗試編輯每日行程與旅程資訊。','查看可用；未授權編輯被拒絕。','C 已加入但無編輯權'],
  ['會員旅程','會員 A、B','旅程聊天室／通知','兩人互傳訊息與回覆，查看通知。','訊息及通知在雙方畫面同步。','A、B 同一旅程'],
  ['會員旅程','會員 A','附件／匯出','上傳測試附件，產生旅遊手冊並匯出 Excel。','附件可開啟；手冊與 Excel 可下載且內容正確。','一筆完整測試旅程'],
  ['會員旅程','會員 A','我的收藏','收藏景點、餐廳、住宿或交通結果，進我的收藏查看，再取消。','收藏狀態與清單一致。','可收藏的測試資料'],
  ['會員旅程','會員 A','個人資料／頭像','更新名稱與頭像，再查看旅程團員及其他會員卡片。','顯示最新資料，重新整理後一致。','測試頭像圖片'],
  ['會員旅程','會員 A','刪除與還原','刪除測試旅程，再從可恢復處還原。','清單與詳情狀態隨操作正確變化。','僅使用測試旅程'],
  ['揪團資格','會員 B','尋找旅伴首頁','切換依行程找旅伴、交友揪團兩個分頁。','分頁與各自內容正常顯示。','會員 B 已登入'],
  ['揪團資格','會員 B','交友揪團','尚未取得資格時嘗試參加或發起揪團。','顯示資格條件，不能繞過限制。','未取得資格的測試帳號'],
  ['揪團資格','會員 B、內容管理員','使用申請','B 綁定 LINE 並提交申請；管理員在交友揪團管理審核。','申請與審核狀態在兩邊同步。','LINE 帳號及內容管理員'],
  ['揪團資格','內容管理員、會員 B','官方活動','管理員建立測試活動與報名截止；B 報名，活動後完成報到。','截止後不能報名；報到紀錄及揪團資格正確更新。','測試活動與可控日期'],
  ['交友揪團','會員 A','發起揪團','建立未來揪團，填日期、地點、人數、報名截止並送出。','揪團出現在搜尋結果，詳情正確。','A 已具備發團資格'],
  ['交友揪團','會員 B','搜尋與申請','用地點、日期等條件搜尋，開啟揪團詳情並申請加入。','能找到揪團；主揪看到待審核申請。','B 已具備參加資格'],
  ['交友揪團','會員 A、B','申請審核','A 核准 B，另拒絕一筆測試申請。','B 可進入團內；被拒者不能進入。','至少兩筆申請'],
  ['交友揪團','會員 A、B','團員權限','A 將 B 設為查看或共同編輯，B 分別嘗試修改。','B 的功能隨權限正確開放或限制。','B 已被核准'],
  ['交友揪團','會員 A、B','聊天室／相簿／行程','在團內傳訊、上傳照片、查看或編輯關聯行程。','資料同步；未授權者不能操作。','已核准的測試團'],
  ['交友揪團','會員 A','成團確認','報名截止後由主揪確認成團或未成團。','揪團狀態更新，團員收到對應通知。','已達測試截止時間'],
  ['交友揪團','會員 A','出席標記','出發當天標記有到，行程結束後測未到。','有到與未到按鈕於各自允許時間出現，狀態同步。','測試團已到對應日期'],
  ['交友揪團','會員 A','取消與恢復','取消測試揪團，再按恢復揪團。','取消與恢復狀態正確，團員存取隨之變化。','僅使用測試團'],
  ['交友揪團','會員 B、內容管理員','揪團檢舉','B 檢舉測試揪團；管理員到揪團檢舉查看。','檢舉出現在管理清單並可處理。','測試團與測試原因'],
  ['內容管理','內容管理員、會員','景點／餐廳／住宿','新增、編輯各一筆測試資料，附照片後到會員頁查看。','管理端與前台內容一致；圖片可載入。','測試圖片'],
  ['內容管理','內容管理員','CSV／國家城市／分類','匯入少量測試 CSV，檢查國家、城市與分類。','筆數及欄位正確，搜尋選項同步。','測試 CSV'],
  ['內容管理','內容管理員','Google 地圖匯入','搜尋一筆地點，預覽後匯入，檢查地址與照片。','有金鑰時資料可取得，匯入內容正確。','Google Maps 金鑰'],
  ['內容管理','會員、內容管理員','資料提案／相簿審核','會員提交資料或照片；管理員核准與退回各一筆。','核准資料公開，退回資料不公開。','兩筆測試提案'],
  ['內容管理','內容管理員','交友揪團管理','逐一開啟使用申請、國際揪團資格、官方活動、聊天室、揪團檢舉、旅遊人格統計。','各頁正常載入，管理結果反映在會員端。','內容管理員權限'],
  ['內容管理','內容管理員','AI 資料／統計／紀錄','開啟 AI 資料維護、統計報表及操作紀錄。','頁面可開啟，測試操作有合理紀錄。','內容管理員權限'],
  ['系統管理','系統管理員','側邊選單','逐一點主畫面、帳號管理、公開行程管理、揪團提早開放、敏感詞、問題回報、公告、輪播圖、統計、操作紀錄。','切換後選單項目保持一致，頁面可載入。','系統管理員帳號'],
  ['系統管理','系統管理員','帳號與權限','調整測試帳號狀態或內容管理員權限，重新登入檢查。','可見選單與操作符合新權限。','僅用測試帳號'],
  ['系統管理','系統管理員、訪客','公開內容','審核測試公開行程、處理問題回報、發布測試公告並更新輪播圖。','前台正確反映管理結果。','測試內容與圖片'],
  ['系統管理','系統管理員','統計與操作紀錄','查看統計報表及剛才操作的紀錄。','報表載入，紀錄時間及操作合理。','已完成前述操作'],
  ['系統管理','系統管理員','角色邊界','確認系統管理選單不含國際揪團資格；直接貼內容管理頁網址。','無權限時不可進入內容管理操作。','兩種管理員帳號'],
  ['外部服務','會員','航班／高鐵／飯店','輸入搜尋條件，檢查篩選、收藏、地圖與外部連結。','結果符合條件；連結開啟目標正確。','外部資料服務可用'],
  ['外部服務','會員','AI 行程草稿','有有效金鑰時產生草稿；另確認缺金鑰時提示。','可產生合理草稿；缺金鑰時明確提示。','AI 服務金鑰'],
  ['外部服務','會員','SMTP 郵件','在同學實際使用的電腦或部署環境重測忘記密碼。','測試信箱可收到郵件。','各環境 SMTP 設定'],
  ['外部服務','會員','LINE 機器人','啟動 Flask、ngrok 與 Webhook，傳下一趟旅程、待辦事項、我的行程、位置訊息及未辨識文字。','各指令回覆預期內容；未辨識文字顯示使用說明。','LINE Webhook 與 ngrok'],
  ['回歸檢查','所有角色','網址權限','登出後直接貼會員頁及管理頁網址；用不同角色嘗試管理頁。','無權限者被拒絕或引導登入。','五種測試帳號'],
  ['回歸檢查','所有角色','手機版面','用手機寬度重測側邊選單、表單、卡片、按鈕與表格。','主要操作可見且可點，無遮擋。','瀏覽器裝置模擬'],
];

const wb = Workbook.create();
const sh = wb.worksheets.add('完整測試流程');
sh.showGridLines = false;
sh.tabColor = '#0A6678';
sh.getRange('A2').values = [['走吧揪團｜系統完整測試流程']];
sh.getRange('A2:K2').format.font = {name:'Arial',size:15,bold:true,color:'#163746'};
sh.getRange('A3:K3').format.borders = {bottom:{style:'thin',color:'#76B6C2'}};
sh.getRange('A4:D4').values = [['測試總數',cases.length,'通過',null]];
sh.getRange('E4:H4').values = [['失敗',null,'未測試',null]];
sh.getRange('I4:K4').values = [['略過',null,'']];
const first=9, last=first+cases.length-1;
sh.getRange('D4').formulas = [[`=COUNTIFS(H${first}:H${last},"通過")`]];
sh.getRange('F4').formulas = [[`=COUNTIFS(H${first}:H${last},"失敗")`]];
sh.getRange('H4').formulas = [[`=COUNTIFS(H${first}:H${last},"未測試")`]];
sh.getRange('J4').formulas = [[`=COUNTIFS(H${first}:H${last},"略過")`]];
sh.getRange('A5').values = [['測試方式：依序執行；在「結果」選擇狀態，失敗時記錄實際情況與畫面。']];
sh.getRange('A6').values = [['測試資料：使用測試帳號及測試行程／揪團；需外部金鑰的項目，可在未設定時標記「略過」。']];
sh.getRange('A5:K6').format.font = {name:'Arial',size:10,color:'#536D79'};
sh.getRange('A8:K8').values = [['編號','階段','使用角色','測試位置','操作步驟','預期結果','前置條件','結果','實際情況／錯誤訊息','測試人','測試日期']];
sh.getRange('A8:K8').format = {fill:'#0A6678',font:{name:'Arial',size:10,bold:true,color:'#FFFFFF'},rowHeight:32,verticalAlignment:'center'};
sh.getRange('A8:K8').format.borders = {insideVertical:{style:'thin',color:'#FFFFFF'}};
const data=cases.map((c,i)=>[i+1,...c,'未測試','','','']);
sh.getRange(`A${first}:K${last}`).values=data;
sh.getRange(`A${first}:K${last}`).format.font = {name:'Arial',size:10,color:'#203744'};
sh.getRange(`A${first}:K${last}`).format.verticalAlignment='center';
sh.getRange(`A${first}:K${last}`).format.rowHeight=43;
sh.getRange(`D${first}:G${last}`).format.wrapText=true;
sh.getRange(`I${first}:I${last}`).format.wrapText=true;
sh.getRange(`H${first}:K${last}`).format.fill='#FFF8E6';
sh.getRange(`H${first}:H${last}`).dataValidation={rule:{type:'list',values:['未測試','通過','失敗','略過']}};
sh.getRange(`H${first}:H${last}`).conditionalFormats.add('containsText',{text:'失敗',format:{fill:'#FDE8E8',font:{color:'#B42318',bold:true}}});
sh.getRange(`H${first}:H${last}`).conditionalFormats.add('containsText',{text:'通過',format:{fill:'#E8F5EE',font:{color:'#176B42',bold:true}}});
sh.getRange(`H${first}:H${last}`).conditionalFormats.add('containsText',{text:'略過',format:{fill:'#E9EEF3',font:{color:'#627481'}}});
sh.getRange(`K${first}:K${last}`).setNumberFormat('yyyy-mm-dd');
sh.getRange(`A${first}:A${last}`).setNumberFormat('0');
const widths={A:7,B:15,C:22,D:26,E:57,F:62,G:30,H:12,I:45,J:15,K:16};
for(const [col,width] of Object.entries(widths)) sh.getRange(`${col}:${col}`).format.columnWidth=width;
sh.getRange(`A8:A${last}`).format.horizontalAlignment='center';
sh.getRange(`H8:H${last}`).format.horizontalAlignment='center';
sh.getRange('A4:K4').format.font={name:'Arial',size:11,bold:true,color:'#163746'};
sh.getRange('B4').format.font={name:'Arial',size:13,bold:true,color:'#0A6678'};
sh.getRange('D4').format.font={name:'Arial',size:13,bold:true,color:'#176B42'};
sh.getRange('F4').format.font={name:'Arial',size:13,bold:true,color:'#B42318'};
sh.freezePanes.freezeRows(8);
sh.tables.add(`A8:K${last}`,true,'SystemTestCases');
wb.recalculate();
const summary=await wb.inspect({kind:'table',range:'完整測試流程!A4:J4',include:'values,formulas',tableMaxRows:1,tableMaxCols:10,maxChars:1000});
console.log(summary.ndjson);
const errors=await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!',options:{useRegex:true,maxResults:30},summary:'公式錯誤掃描',maxChars:1000});
console.log(errors.ndjson);
const check=await wb.inspect({kind:'table',range:'完整測試流程!A8:K12',include:'values,formulas',tableMaxRows:5,tableMaxCols:11,maxChars:2500});
console.log(check.ndjson);
const preview=await wb.render({sheetName:'完整測試流程',range:'A2:H12',scale:1,format:'png'});
await fs.writeFile(`${outputDir}/preview.png`,new Uint8Array(await preview.arrayBuffer()));
await fs.mkdir(outputDir,{recursive:true});
const xlsx=await SpreadsheetFile.exportXlsx(wb);
await xlsx.save(`${outputDir}/走吧揪團_系統完整測試流程.xlsx`);
console.log(`Exported ${cases.length} cases to ${outputDir}/走吧揪團_系統完整測試流程.xlsx`);
