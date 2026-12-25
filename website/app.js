(function () {
  const SCENARIOS = {
    interview: {
      question: '"Why use a cache with a TTL instead of invalidating on every write?"',
      mode: 'Xavi · General · 410ms',
      cue: 'Lead with why invalidation is tricky, then own the staleness tradeoff.',
      answer:
        "Manual invalidation gets messy fast once multiple paths update the same data — it's really easy to miss one and leave stale rows stuck forever. A short TTL keeps the logic dead simple because data cleans itself up, and the tradeoff is just deciding how many seconds of slightly old data users can tolerate.",
      citations: [],
    },
    general: {
      question: '"Can you explain what an API is?"',
      mode: 'Xavi · General · 340ms',
      cue: 'Keep it plain with a quick everyday comparison — no jargon.',
      answer:
        'An API is just the agreed way two pieces of software talk to each other. Like ordering from a menu — your app asks for specific data or an action, and the server sends back the result without you needing to know how it built it.',
      citations: [],
    },
    context: {
      question: '"How are we keeping status updates from going stale on rapid toggles?"',
      mode: 'Xavi · Context · 520ms',
      cue: 'Name the race condition first, then explain the version check plainly.',
      answer:
        'Fast back-to-back toggles could finish out of order and overwrite newer state with an older one. Tracking the observed generation lets us verify the controller has actually caught up before updating the status.',
      citations: ['api/reconcile.go:118-162', 'design-notes.md:24-48'],
    },
    smalltalk: {
      question: '"Hey, how is your week going?"',
      mode: 'Xavi · General · 290ms',
      cue: 'Warm and brief — mirror their energy without pitching your work.',
      answer: "Going well, thanks! Busy few days, nothing crazy — how's yours been?",
      citations: [],
    },
  };

  const prefersReduced =
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const hudQuestion = document.getElementById('hudQuestion');
  const hudModePill = document.getElementById('hudModePill');
  const hudCue = document.getElementById('hudCue');
  const hudAnswer = document.getElementById('hudAnswer');
  const hudCitations = document.getElementById('hudCitations');
  const scenarioTabs = document.querySelectorAll('.scenario-tab');

  let typeTimer = null;

  function renderScenario(key) {
    const data = SCENARIOS[key];
    if (!data || !hudAnswer) return;

    if (typeTimer) {
      clearInterval(typeTimer);
      typeTimer = null;
    }

    hudQuestion.textContent = data.question;
    hudModePill.textContent = data.mode;
    hudCue.textContent = data.cue;

    hudCitations.innerHTML = '';
    if (data.citations.length > 0) {
      data.citations.forEach((label) => {
        const chip = document.createElement('span');
        chip.textContent = label;
        hudCitations.appendChild(chip);
      });
      hudCitations.hidden = false;
    } else {
      hudCitations.hidden = true;
    }

    if (prefersReduced) {
      hudAnswer.textContent = data.answer;
      return;
    }

    const words = data.answer.split(' ');
    let idx = 0;
    hudAnswer.textContent = '';
    typeTimer = setInterval(() => {
      if (idx >= words.length) {
        clearInterval(typeTimer);
        typeTimer = null;
        return;
      }
      hudAnswer.textContent += (idx === 0 ? '' : ' ') + words[idx];
      idx += 1;
    }, 28);
  }

  scenarioTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      scenarioTabs.forEach((t) => {
        t.classList.remove('active');
        t.setAttribute('aria-selected', 'false');
      });
      tab.classList.add('active');
      tab.setAttribute('aria-selected', 'true');
      renderScenario(tab.getAttribute('data-scenario'));
    });
  });

  // Initial scenario
  renderScenario('interview');

  // Screen-share perspective toggle
  const meetingStage = document.getElementById('meetingStage');
  const shareHiddenNote = document.getElementById('shareHiddenNote');
  const shareStateLabel = document.getElementById('shareStateLabel');
  const shareBtns = document.querySelectorAll('.share-btn');

  shareBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const view = btn.getAttribute('data-view');
      shareBtns.forEach((b) => {
        const active = b === btn;
        b.classList.toggle('active', active);
        b.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      const hideOverlay = view === 'them';
      meetingStage.classList.toggle('them-view', hideOverlay);
      shareHiddenNote.hidden = !hideOverlay;
      shareStateLabel.textContent = hideOverlay
        ? 'Participant view · Overlay excluded'
        : 'Screen sharing active';
    });
  });

  // Copy install commands
  const copyBtn = document.getElementById('copyInstall');
  const installCmd = document.getElementById('installCmd');
  if (copyBtn && installCmd) {
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(installCmd.innerText.trim());
        copyBtn.textContent = 'Copied';
        setTimeout(() => {
          copyBtn.textContent = 'Copy';
        }, 1600);
      } catch {
        copyBtn.textContent = 'Select & copy';
      }
    });
  }

  // Mobile nav drawer
  const menuToggle = document.getElementById('menuToggle');
  const mobileNav = document.getElementById('mobileNav');
  if (menuToggle && mobileNav) {
    menuToggle.addEventListener('click', () => {
      const open = menuToggle.getAttribute('aria-expanded') === 'true';
      menuToggle.setAttribute('aria-expanded', open ? 'false' : 'true');
      mobileNav.hidden = open;
    });
    mobileNav.querySelectorAll('a').forEach((link) => {
      link.addEventListener('click', () => {
        menuToggle.setAttribute('aria-expanded', 'false');
        mobileNav.hidden = true;
      });
    });
  }
})();
