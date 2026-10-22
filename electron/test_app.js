const { app } = require('electron');
console.log('app type:', typeof app);
console.log('app keys:', app ? Object.keys(app).slice(0,10).join(',') : 'N/A');
app.whenReady().then(() => {
  console.log('App ready!');
  app.quit();
});
